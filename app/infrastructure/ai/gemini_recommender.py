"""Analysis agent (AI agent 2), second task: proposes schedule changes that increase free time (F-38, F-41, AN-4).

The agent only proposes. Its answer is checked here for structure and again by the application for content
(RecommendationService), and nothing changes until the user accepts a proposal (N-24).
"""

import json
from datetime import date, time, timedelta

from app.application.errors import RecommendationFailed
from app.application.ports import ProposedChange, RecommendationRequest, RecommendationResult
from app.application.validation import format_time
from app.domain.entities import RecommendationType, StudyEvent, WorkShift
from app.domain.free_time import from_minutes, parse_hhmm, to_minutes
from app.domain.rules import MAX_RECOMMENDATIONS_PER_REQUEST, MAX_SHIFT_MOVE_MINUTES
from app.infrastructure.ai.gemini_client import JsonClient, RetriesExhausted, call_with_retries

_PROMPT = """You help a working student to get more free time in one week of the timetable. You receive JSON with the
study events (classes) that take place that week (a study event repeats on its "day_of_week"; "mandatory": true means
the class is important and must never be skipped; "subgroup" is the "Pogrupis" number, 0 = the whole stream), the
work shifts of the week (each on its "date"), the current conflicts (overlaps of a class and a work shift) and the
free time blocks ("day_start"-"day_end" gaps of at least
"min_free_minutes"). "alternatives" are classes of other subgroups of the same subject that the student does not
attend now.
Propose at most %d changes that increase the total free time or remove conflicts. Allowed changes, and ONLY these:
  - "MOVE" of a WORK SHIFT, same length, inside day_start-day_end, without overlapping anything new, in one of two ways:
      a) the same day: change its start time slightly (at most %d minutes earlier or later), or
      b) ANOTHER DAY of the same week: set "new_date" to that day and "new_start" to the new start time.
    Work shifts are NEVER removed, shortened or cancelled.
  - "REMOVE" of a CLASS (the student skips it): only a study event with "mandatory": false. Never a mandatory class.
  - "SWITCH_GROUP": attend a class of another subgroup instead of the current one: "study_event_id" is the class
    the student attends now (subgroup other than 0), "switch_to_event_id" is an entry of "alternatives" with the
    same subject and type but another subgroup. It must not overlap any other class.
Do not move classes: their times are set by the university. Prefer the smallest change that helps; prefer moving a
shift to skipping a class when both solve the same problem.
HARD RULES (a proposal that breaks one is discarded by the system):
  1. A proposal must never create a new conflict: the changed shift or class must not overlap ANY other class or shift
     of that day afterwards, not only the one it overlapped before. Never trade one conflict for another.
  2. Check every class of that day (all entries of "study_events" with the same "day_of_week" as the shift's "date")
     against the new interval start-end before you propose it.
  3. Each work shift has "allowed_new_starts": the ranges of "new_start" values on its own day that cause no overlap,
     are within the allowed move distance and keep the shift inside day_start-day_end. It also has
     "allowed_other_days": for every other day of the week the ranges of "new_start" values that cause no overlap.
     For a MOVE on the same day, "new_start" MUST lie inside "allowed_new_starts"; for a MOVE to another day,
     "new_date" and "new_start" MUST come from "allowed_other_days". Without "new_date" the shift stays on its day.
  3b. If a shift cannot be moved on its own day without leaving a conflict (empty "allowed_new_starts"), propose
     moving it to another day from "allowed_other_days". Prefer the day with the least load and a start time close
     to the original one. Never propose a day that is not listed.
  4. Prefer a proposal that removes a conflict AND does not reduce the free time. Never propose a change that makes
     the total free time smaller unless it removes a conflict completely.
  5. Never propose two changes for the same shift or class in one answer; they are alternatives, so make them
     different from each other.
If "rejected" is present, the user did not like those proposals. Never propose the same change again (same shift or
class with the same "new_start"). Read every "notes" as a constraint of the user and obey it for ALL new proposals,
not only for that one: for example "I cannot work at that time" means do not propose a shift that overlaps the
hours of the rejected proposal; choose a clearly different time, a different kind of change or return [].
If a note names a day or a time (for example "better on Friday", "start at 10"), use exactly that day and that start
time when it is inside the allowed ranges; a rejected proposal's day and start time must never be proposed again.
Return ONLY a JSON array (no extra text) whose elements are:
  {"type": "MOVE" | "REMOVE" | "SWITCH_GROUP", "study_event_id": <int or null>, "work_shift_id": <int or null>,
   "switch_to_event_id": <int, SWITCH_GROUP only, otherwise null>,
   "new_start": "HH:MM" (MOVE only, otherwise null), "new_date": "YYYY-MM-DD" (MOVE of a shift to another day only,
   otherwise null), "free_time_change_min": <int>, "reason": "<one short sentence>"}
MOVE has work_shift_id set and study_event_id null; REMOVE has study_event_id set and work_shift_id null;
SWITCH_GROUP has study_event_id and switch_to_event_id set and work_shift_id null.
If nothing useful can be done, return [].

Data:
"""


class ScheduleRecommendationAgent:
    def __init__(self, client: JsonClient):
        self._client = client

    def recommend(self, request: RecommendationRequest) -> RecommendationResult:
        prompt = _PROMPT % (MAX_RECOMMENDATIONS_PER_REQUEST, MAX_SHIFT_MOVE_MINUTES) + _serialize(request)
        known_events = {e.id for e in request.events}
        known_shifts = {s.id for s in request.shifts}
        known_alternatives = {a.id for a in request.alternatives}

        def attempt() -> list[ProposedChange]:
            return parse_proposals(
                self._client.generate_json(prompt), known_events, known_shifts, known_alternatives
            )

        try:
            proposals, attempts = call_with_retries(attempt)
        except RetriesExhausted as exc:
            raise RecommendationFailed(
                f"Recommendations failed after {exc.attempts} attempts: {exc.last_error}", exc.attempts
            )
        return RecommendationResult(proposals, attempts)


def _serialize(request: RecommendationRequest) -> str:
    def interval(item) -> dict:
        return {"id": item.id, "start": format_time(item.start_time), "end": format_time(item.end_time)}

    def study_event(event: StudyEvent) -> dict:
        return {
            **interval(event),
            "subject": event.subject_name,
            "type": event.event_type.name,
            "day_of_week": event.weekday.value,
            "mandatory": event.is_mandatory,
            "subgroup": event.subgroup,
        }

    def work_shift(shift: WorkShift) -> dict:
        return {
            **interval(shift),
            "workplace": shift.workplace_name,
            "date": shift.work_date.isoformat(),
            "allowed_new_starts": _allowed_starts(shift, request),
            "allowed_other_days": _allowed_other_days(shift, request),
        }

    def rejected(item) -> dict:
        return {
            "type": item.recommendation_type.name,
            "study_event_id": item.study_event_id,
            "work_shift_id": item.work_shift_id,
            "new_start": format_time(item.new_start_time) if item.new_start_time else None,
            "switch_to_event_id": item.switch_to_event_id,
            "notes": item.notes or "",
        }

    data = {
        "week": request.week_start.isoformat(),
        "day_start": format_time(request.config.day_start),
        "day_end": format_time(request.config.day_end),
        "min_free_minutes": request.config.min_minutes,
        "study_events": [study_event(e) for e in request.events],
        "alternatives": [study_event(a) for a in request.alternatives],
        "work_shifts": [work_shift(s) for s in request.shifts],
        "conflicts": [
            {"study_event_id": c.study_event_id, "work_shift_id": c.work_shift_id, "overlap_minutes": c.overlap_minutes}
            for c in request.conflicts
        ],
        "free_time_blocks": [
            {"date": b.day.isoformat(), "start": format_time(b.start), "end": format_time(b.end),
             "minutes": b.duration_minutes}
            for b in request.free_blocks
        ],
    }
    if request.rejected:
        data["rejected"] = [rejected(item) for item in request.rejected]
    return json.dumps(data, ensure_ascii=False)


_STEP_MINUTES = 5


def _allowed_starts(shift: WorkShift, request: RecommendationRequest) -> list[str]:
    """Ranges "HH:MM-HH:MM" of start times to which `shift` can be moved without overlapping any class or other shift
    that day (same rules as the checks of the application); computed here so the model does not have to guess."""
    current = to_minutes(shift.start_time)
    return _start_ranges(shift, request, shift.work_date, current - MAX_SHIFT_MOVE_MINUTES,
                         current + MAX_SHIFT_MOVE_MINUTES, skip=current)


def _allowed_other_days(shift: WorkShift, request: RecommendationRequest) -> dict[str, list[str]]:
    """The same for every other day of the week: date -> ranges of start times; days with no room are left out."""
    found = {}
    for offset in range(7):
        day = request.week_start + timedelta(days=offset)
        if day != shift.work_date:
            ranges = _start_ranges(shift, request, day, 0, 24 * 60)
            if ranges:
                found[day.isoformat()] = ranges
    return found


def _start_ranges(
    shift: WorkShift, request: RecommendationRequest, day: date, first: int, last: int, skip: int | None = None
) -> list[str]:
    length = to_minutes(shift.end_time) - to_minutes(shift.start_time)
    busy = [
        (to_minutes(e.start_time), to_minutes(e.end_time)) for e in request.events if e.weekday.index == day.weekday()
    ] + [
        (to_minutes(o.start_time), to_minutes(o.end_time))
        for o in request.shifts if o.id != shift.id and o.work_date == day
    ]
    lowest = max(first, to_minutes(request.config.day_start))
    highest = min(last, to_minutes(request.config.day_end) - length)
    ranges: list[list[int]] = []
    for start in range(lowest, highest + 1):
        if start == skip or any(start < b_end and b_start < start + length for b_start, b_end in busy):
            continue
        if ranges and start - ranges[-1][1] == 1:
            ranges[-1][1] = start
        else:
            ranges.append([start, start])
    return [f"{format_time(from_minutes(a))}-{format_time(from_minutes(b))}" for a, b in ranges]


def parse_proposals(
    data, known_events: set[int], known_shifts: set[int], known_alternatives: set[int] = frozenset()
) -> list[ProposedChange]:
    """Validate the structure of the agent's answer (F-14, N-52); raises ValueError if it is wrong."""
    if not isinstance(data, list):
        raise ValueError("Response must be a JSON array.")

    proposals = []
    for item in data:
        if not isinstance(item, dict):
            raise ValueError("Every entry must be a JSON object.")
        try:
            kind = {
                "MOVE": RecommendationType.MOVE,
                "REMOVE": RecommendationType.REMOVE,
                "SWITCH_GROUP": RecommendationType.SWITCH_GROUP,
            }[item.get("type")]
        except (KeyError, TypeError):
            raise ValueError("'type' must be MOVE, REMOVE or SWITCH_GROUP.")

        event_id, shift_id = item.get("study_event_id"), item.get("work_shift_id")
        if (event_id is None) == (shift_id is None):
            raise ValueError("Exactly one of study_event_id and work_shift_id must be set.")
        if event_id is not None and (not isinstance(event_id, int) or event_id not in known_events):
            raise ValueError("Response contains an unknown study event ID.")
        if shift_id is not None and (not isinstance(shift_id, int) or shift_id not in known_shifts):
            raise ValueError("Response contains an unknown work shift ID.")

        switch_to = item.get("switch_to_event_id")
        if kind == RecommendationType.SWITCH_GROUP:
            if event_id is None or not isinstance(switch_to, int) or switch_to not in known_alternatives:
                raise ValueError("SWITCH_GROUP needs study_event_id and a known alternative switch_to_event_id.")
        else:
            switch_to = None

        new_start = _parse_start(item.get("new_start")) if kind == RecommendationType.MOVE else None
        new_date = _parse_date(item.get("new_date")) if kind == RecommendationType.MOVE and shift_id is not None else None
        change = item.get("free_time_change_min", 0)
        if isinstance(change, bool) or not isinstance(change, int):
            raise ValueError("'free_time_change_min' must be an integer.")
        reason = item.get("reason")
        reason = reason.strip()[:500] if isinstance(reason, str) else None
        proposals.append(ProposedChange(kind, event_id, shift_id, new_start, change, reason, switch_to, new_date))
    return proposals


def _parse_date(value) -> date | None:
    """The optional "new_date" (YYYY-MM-DD) of a shift moved to another day; null or missing = the same day."""
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("'new_date' must be YYYY-MM-DD or null.")


def _parse_start(value) -> time:
    if not isinstance(value, str):
        raise ValueError("A MOVE needs 'new_start' as HH:MM.")
    try:
        return parse_hhmm(value)
    except ValueError:
        raise ValueError("A MOVE needs 'new_start' as HH:MM.")
