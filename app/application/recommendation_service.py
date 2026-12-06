"""Recommendations to change the schedule: request, check, compare, accept and reject (F-38..F-42, US-18..US-20).

AI agent 2 only proposes. Every proposal is checked here by fixed rules (KVK-11) and its effect is recomputed from
the week's data; the schedule changes only when the user accepts (N-24). Accepting goes through the normal lecture
and work shift services, so conflicts are searched again and the calendar is updated like after any manual edit.
"""

import logging
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from app.application.errors import RecommendationError, RecommendationFailed, ValidationFailed
from app.application.event_rows import ReviewRow
from app.application.ports import (
    AiRequestLog,
    ConflictRepository,
    ProposedChange,
    RecommendationRepository,
    RecommendationRequest,
    ScheduleRecommender,
    ScheduleRepository,
    WorkShiftRepository,
)
from app.application.study_event_service import StudyEventService
from app.application.validation import format_time
from app.application.week_view_service import monday_of
from app.application.work_shift_service import WorkShiftService
from app.domain.entities import (
    AiRequestType,
    DetectedConflict,
    Recommendation,
    RecommendationStatus,
    RecommendationType,
    StudyEvent,
    WorkShift,
)
from app.domain.free_time import DEFAULT_FREE_TIME, FreeTimeBlock, FreeTimeConfig, to_minutes
from app.domain.rules import (
    MAX_RECOMMENDATION_NOTES_LENGTH,
    MAX_RECOMMENDATIONS_PER_REQUEST,
    MAX_SHIFT_MOVE_MINUTES,
)
from app.domain.week_plan import ScheduleComparison, WeekPlan, runs_in_week

log = logging.getLogger(__name__)

_DROPPED_NOTE = (
    "The system dropped this proposal: it repeats an earlier one or breaks a rule. Propose a DIFFERENT time or day "
    "and follow the user's notes of the rejected proposals exactly."
)


@dataclass(frozen=True)
class RecommendationItem:
    """A recommendation with the lecture or shift it refers to (None if that record no longer exists)."""

    recommendation: Recommendation
    event: StudyEvent | None = None
    shift: WorkShift | None = None
    switch_to: StudyEvent | None = None  # SWITCH_GROUP: the class of the other subgroup


@dataclass(frozen=True)
class DayComparison:
    """The day that changes, before and after a proposal (F-42)."""

    day: date
    free_blocks_before: list[FreeTimeBlock]
    free_blocks_after: list[FreeTimeBlock]
    event_before: StudyEvent | None = None
    event_after: StudyEvent | None = None
    shift_before: WorkShift | None = None
    shift_after: WorkShift | None = None
    new_day: date | None = None  # a shift moved to another day: that day (free time blocks below)
    new_day_blocks_before: list[FreeTimeBlock] = field(default_factory=list)
    new_day_blocks_after: list[FreeTimeBlock] = field(default_factory=list)


@dataclass(frozen=True)
class ComparisonView:
    item: RecommendationItem
    comparison: ScheduleComparison
    day: DayComparison


class RecommendationService:
    def __init__(
        self,
        schedules: ScheduleRepository,
        shifts: WorkShiftRepository,
        conflicts: ConflictRepository,
        recommendations: RecommendationRepository,
        recommender: ScheduleRecommender,
        ai_log: AiRequestLog,
        study_events: StudyEventService,
        work_shifts: WorkShiftService,
        config: FreeTimeConfig = DEFAULT_FREE_TIME,
    ):
        self._schedules = schedules
        self._shifts = shifts
        self._conflicts = conflicts
        self._recommendations = recommendations
        self._recommender = recommender
        self._ai_log = ai_log
        self._study_events = study_events
        self._work_shifts = work_shifts
        self._config = config

    # ------------------------------------------------------------------ the week

    def week_plan(self, user_id: int, week_start: date) -> WeekPlan:
        week_start = monday_of(week_start)
        week_end = week_start + timedelta(days=6)
        events = [
            e for e in self._schedules.list_study_events(user_id, week_start, week_end) if runs_in_week(e, week_start)
        ]
        shifts = [s for s in self._shifts.list_for_user(user_id) if week_start <= s.work_date <= week_end]
        alternatives = [
            e for e in self._schedules.list_study_events(user_id, week_start, week_end, include_inactive=True)
            if not e.is_active and runs_in_week(e, week_start)
        ]
        return WeekPlan(week_start, events, shifts, alternatives)

    # ------------------------------------------------------------------ requesting (F-38, F-39)

    def request_recommendations(
        self, user_id: int, week_start: date, consent: bool, weeks: int = 1
    ) -> list[Recommendation]:
        """Ask AI agent 2 for proposals for the week and for the `weeks - 1` weeks after it (each week is its own
        request, N-54) and keep the valid ones. Weeks with nothing to propose or whose request failed are skipped
        as long as some week gave proposals. Raises RecommendationError."""
        if not consent:
            raise RecommendationError(RecommendationError.CONSENT_REQUIRED)
        week_start = monday_of(week_start)
        created, last_error = [], None
        for offset in range(weeks):
            week = week_start + timedelta(weeks=offset)
            try:
                created += self._ask(user_id, week, self._rejected(user_id, week))
            except RecommendationError as exc:
                if exc.code not in (RecommendationError.NOTHING_TO_SUGGEST, RecommendationError.FAILED):
                    raise
                if last_error is None or exc.code == RecommendationError.FAILED:
                    last_error = exc
        if not created:
            raise last_error
        return created

    def _rejected(self, user_id: int, week_start: date) -> list[Recommendation]:
        """The week's rejected proposals with their notes: the agent must not repeat them (F-41)."""
        return [
            r for r in self._recommendations.list_for_week(user_id, week_start)
            if r.status == RecommendationStatus.REJECTED
        ]

    def _ask(
        self, user_id: int, week_start: date, rejected: list[Recommendation], retry: bool = False
    ) -> list[Recommendation]:
        plan = self.week_plan(user_id, week_start)
        if not plan.events and not plan.shifts:
            raise RecommendationError(RecommendationError.NOTHING_TO_SUGGEST)

        week_events = {e.id for e in plan.events}
        week_shifts = {s.id for s in plan.shifts}
        active = [
            DetectedConflict(c.study_event_id, c.work_shift_id, c.overlap_minutes)
            for c in self._conflicts.list_active(user_id)
            if c.study_event_id in week_events and c.work_shift_id in week_shifts
        ]
        request = RecommendationRequest(
            week_start, plan.events, plan.shifts, active, plan.free_blocks(self._config), self._config, rejected,
            plan.alternatives,
        )

        request_id = self._ai_log.start(user_id, AiRequestType.RECOMMENDATION)
        try:
            result = self._recommender.recommend(request)
        except RecommendationFailed as exc:  # N-52: the schedule and the earlier proposals stay as they were
            log.warning("Recommendation request failed: %s", exc)
            self._ai_log.finish(request_id, exc.attempts, str(exc))
            raise RecommendationError(RecommendationError.FAILED) from exc
        except Exception as exc:  # noqa: BLE001 - an unexpected adapter failure must not break the page
            log.exception("Unexpected recommendation error")
            self._ai_log.finish(request_id, 0, str(exc))
            raise RecommendationError(RecommendationError.FAILED) from exc
        self._ai_log.finish(request_id, result.attempts, None)

        known = list(rejected) + [
            r for r in self._recommendations.list_for_week(user_id, week_start)
            if r.status == RecommendationStatus.PROPOSED
        ]
        valid = self._verify(user_id, week_start, plan, result.proposals, known)
        if not valid and result.proposals and rejected and not retry:
            # Every proposal was a repeat or broke a rule: tell the agent so once, with the dropped proposals as
            # rejected ones, and let it answer again (a small model often repeats what the user just rejected).
            dropped = [
                Recommendation(None, user_id, week_start, p.recommendation_type, p.study_event_id, p.work_shift_id,
                               p.new_start_time, 0, 0, RecommendationStatus.REJECTED, notes=_DROPPED_NOTE,
                               switch_to_event_id=p.switch_to_event_id, new_date=p.new_date)
                for p in result.proposals
            ]
            return self._ask(user_id, week_start, list(rejected) + dropped, retry=True)
        if not valid:
            raise RecommendationError(RecommendationError.NOTHING_TO_SUGGEST)
        return [self._recommendations.add(r) for r in valid]

    def _verify(
        self,
        user_id: int,
        week_start: date,
        plan: WeekPlan,
        proposals: list[ProposedChange],
        known: list[Recommendation],
    ) -> list[Recommendation]:
        """Keep only proposals that pass the rules of F-39; the numbers are recomputed here (KVK-11)."""
        seen = {_key(r) for r in known}
        valid = []
        for proposal in proposals:
            candidate = Recommendation(
                None, user_id, week_start, proposal.recommendation_type, proposal.study_event_id,
                proposal.work_shift_id, proposal.new_start_time, 0, 0, explanation=proposal.explanation,
                switch_to_event_id=proposal.switch_to_event_id, new_date=proposal.new_date,
            )
            effect = self._effect(plan, candidate)
            if effect is None or _key(candidate) in seen:
                continue
            seen.add(_key(candidate))
            valid.append(replace(candidate, free_time_change=effect[0], conflict_change=effect[1]))
            if len(valid) == MAX_RECOMMENDATIONS_PER_REQUEST:
                break
        return valid

    def _effect(self, plan: WeekPlan, recommendation: Recommendation) -> tuple[int, int] | None:
        """(free time change in minutes, change of the number of conflicts) if the proposal is acceptable, else None.

        Not acceptable: unknown record, removing a work shift or a mandatory study event, moving a work shift by more
        than MAX_SHIFT_MOVE_MINUTES, moving outside DAY_START-DAY_END or onto another record, a new conflict,
        or no gain at all
        (no more free time and no fewer conflicts).
        """
        event = next((e for e in plan.events if e.id == recommendation.study_event_id), None)
        shift = next((s for s in plan.shifts if s.id == recommendation.work_shift_id), None)
        if event is None and shift is None:
            return None
        if recommendation.recommendation_type == RecommendationType.SWITCH_GROUP:
            if not self._can_switch(plan, event, recommendation.switch_to_event_id):
                return None
        elif recommendation.recommendation_type == RecommendationType.REMOVE:
            if shift is not None or event.is_mandatory:
                return None  # a work shift is never removed; only a class that is not mandatory can be skipped
        else:
            target = event or shift
            new_date = recommendation.new_date
            if new_date is not None and (shift is None or not plan.week_start <= new_date <= plan.week_start
                                         + timedelta(days=6)):
                return None  # only a work shift may change its day, and only to another day of the same week
            other_day = new_date is not None and new_date != shift.work_date
            start = to_minutes(recommendation.new_start_time)
            end = start + to_minutes(target.end_time) - to_minutes(target.start_time)
            if start == to_minutes(target.start_time) and not other_day:
                return None
            if shift is not None and not other_day and abs(start - to_minutes(target.start_time)) > MAX_SHIFT_MOVE_MINUTES:
                return None  # on its own day a work shift may only be changed slightly
            if start < to_minutes(self._config.day_start) or end > to_minutes(self._config.day_end):
                return None
            if _collides(plan, event, shift, start, end, new_date if other_day else None):
                return None

        after = plan.with_change(recommendation)
        before_conflicts, after_conflicts = plan.conflicts(), after.conflicts()
        if set(after_conflicts) - set(before_conflicts):
            return None  # a new conflict
        comparison = ScheduleComparison.of(plan, after, self._config)
        if comparison.free_time_change <= 0 and comparison.conflict_change >= 0:
            return None
        return comparison.free_time_change, comparison.conflict_change

    @staticmethod
    def _can_switch(plan: WeekPlan, event: StudyEvent | None, target_id: int | None) -> bool:
        """The other subgroup must teach the same subject and type, differ from the attended one and fit the week."""
        target = next((a for a in plan.alternatives if a.id == target_id), None)
        if event is None or target is None or event.subgroup == 0 or target.subgroup in (0, event.subgroup):
            return False
        if (event.subject_name, event.event_type) != (target.subject_name, target.event_type):
            return False
        start, end = to_minutes(target.start_time), to_minutes(target.end_time)
        return not any(
            o.id != event.id and o.weekday == target.weekday
            and start < to_minutes(o.end_time) and to_minutes(o.start_time) < end
            for o in plan.events
        )

    # ------------------------------------------------------------------ listing and comparing (F-42)

    def list_for_week(self, user_id: int, week_start: date) -> list[RecommendationItem]:
        week_start = monday_of(week_start)
        plan = self.week_plan(user_id, week_start)
        return [
            self._item(r, plan) for r in self._recommendations.list_for_week(user_id, week_start)
        ]

    @staticmethod
    def _item(recommendation: Recommendation, plan: WeekPlan) -> RecommendationItem:
        event = next((e for e in plan.events if e.id == recommendation.study_event_id), None)
        shift = next((s for s in plan.shifts if s.id == recommendation.work_shift_id), None)
        switch_to = next((a for a in plan.alternatives if a.id == recommendation.switch_to_event_id), None)
        return RecommendationItem(recommendation, event, shift, switch_to)

    def compare(self, user_id: int, recommendation_id: int) -> ComparisonView:
        """The week before and after a proposed change; nothing is stored (F-42). Raises RecommendationError."""
        recommendation = self._proposed(user_id, recommendation_id)
        plan = self.week_plan(user_id, recommendation.week_start)
        item = self._item(recommendation, plan)
        if item.event is None and item.shift is None:
            raise RecommendationError(RecommendationError.OUTDATED)
        if recommendation.recommendation_type == RecommendationType.SWITCH_GROUP and item.switch_to is None:
            raise RecommendationError(RecommendationError.OUTDATED)
        after = plan.with_change(recommendation)
        comparison = ScheduleComparison.of(plan, after, self._config)

        day = recommendation.week_start + timedelta(
            days=item.event.weekday.index if item.event else (item.shift.work_date - recommendation.week_start).days
        )
        new_day = recommendation.new_date if recommendation.new_date != day else None
        event_after = item.switch_to or next((e for e in after.events if item.event and e.id == item.event.id), None)
        shift_after = next((s for s in after.shifts if item.shift and s.id == item.shift.id), None)
        return ComparisonView(
            item,
            comparison,
            DayComparison(
                day,
                [b for b in plan.free_blocks(self._config) if b.day == day],
                [b for b in after.free_blocks(self._config) if b.day == day],
                item.event, event_after, item.shift, shift_after,
                new_day,
                [b for b in plan.free_blocks(self._config) if b.day == new_day] if new_day else [],
                [b for b in after.free_blocks(self._config) if b.day == new_day] if new_day else [],
            ),
        )

    # ------------------------------------------------------------------ accepting and rejecting (F-40, F-41)

    def accept(self, user_id: int, recommendation_id: int) -> None:
        """Apply the proposal to the schedule (F-40). Raises RecommendationError."""
        recommendation = self._proposed(user_id, recommendation_id)
        plan = self.week_plan(user_id, recommendation.week_start)
        if self._effect(plan, recommendation) is None:
            raise RecommendationError(RecommendationError.OUTDATED)  # the schedule changed since the proposal

        try:
            if recommendation.study_event_id is not None:
                self._apply_to_event(user_id, recommendation, plan)
            else:
                self._apply_to_shift(user_id, recommendation, plan)
        except ValidationFailed as exc:
            raise RecommendationError(RecommendationError.OUTDATED, str(exc)) from exc
        self._recommendations.set_status(user_id, recommendation_id, RecommendationStatus.ACCEPTED)

    def _apply_to_event(self, user_id: int, recommendation: Recommendation, plan: WeekPlan) -> None:
        event = next(e for e in plan.events if e.id == recommendation.study_event_id)
        if recommendation.recommendation_type == RecommendationType.SWITCH_GROUP:
            removed = self._study_events.switch_group(user_id, event.id, recommendation.switch_to_event_id)
        elif recommendation.recommendation_type == RecommendationType.REMOVE:
            removed = self._study_events.remove_event(user_id, event.id)
        else:
            moved = plan.with_change(recommendation).events
            new = next(e for e in moved if e.id == event.id)
            row = replace(ReviewRow.from_event(event), start_time=format_time(new.start_time),
                          end_time=format_time(new.end_time))
            removed = self._study_events.update_event(user_id, event.id, row) is not None
        if not removed:
            raise RecommendationError(RecommendationError.OUTDATED)

    def _apply_to_shift(self, user_id: int, recommendation: Recommendation, plan: WeekPlan) -> None:
        shift = next(s for s in plan.shifts if s.id == recommendation.work_shift_id)
        if recommendation.recommendation_type == RecommendationType.REMOVE:
            done = self._work_shifts.remove_shift(user_id, shift.id)
        else:
            new = next(s for s in plan.with_change(recommendation).shifts if s.id == shift.id)
            done = self._work_shifts.update_shift(
                user_id, shift.id, shift.workplace_name, new.work_date.isoformat(),
                format_time(new.start_time), format_time(new.end_time),
            ) is not None
        if not done:
            raise RecommendationError(RecommendationError.OUTDATED)

    def reject(self, user_id: int, recommendation_id: int, notes: str, consent: bool) -> list[Recommendation]:
        """Mark the proposal rejected and keep the notes (F-41). With the user's consent the agent is asked again;
        it receives the rejected proposals with their notes and the new proposals are checked like the first ones.

        Returns the new proposals (empty if no consent was given). Raises ValidationFailed for too long notes and
        RecommendationError when the proposal cannot be rejected or the new request fails; the rejection stays.
        """
        notes = (notes or "").strip()
        if len(notes) > MAX_RECOMMENDATION_NOTES_LENGTH:
            raise ValidationFailed({"notes": "too_long"})
        recommendation = self._proposed(user_id, recommendation_id)
        self._recommendations.set_status(user_id, recommendation_id, RecommendationStatus.REJECTED, notes or None)
        if not consent:
            return []
        return self._ask(user_id, recommendation.week_start, self._rejected(user_id, recommendation.week_start))

    def _proposed(self, user_id: int, recommendation_id: int) -> Recommendation:
        recommendation = self._recommendations.get(user_id, recommendation_id)
        if recommendation is None:
            raise RecommendationError(RecommendationError.NOT_FOUND)
        if recommendation.status != RecommendationStatus.PROPOSED:
            raise RecommendationError(RecommendationError.NOT_PROPOSED)
        return recommendation


def _key(recommendation: Recommendation) -> tuple:
    """Two proposals with the same key are the same proposal."""
    return (
        recommendation.recommendation_type,
        recommendation.study_event_id,
        recommendation.work_shift_id,
        recommendation.new_start_time if recommendation.recommendation_type == RecommendationType.MOVE else None,
        recommendation.switch_to_event_id,
        recommendation.new_date,
    )


def _collides(
    plan: WeekPlan, event: StudyEvent | None, shift: WorkShift | None, start: int, end: int,
    new_date: date | None = None,
) -> bool:
    """Whether the moved record would overlap another study event or work shift of the same kind on its day.

    `new_date` is the other day a work shift is moved to (None = it stays on its day). A shift moved to another day
    must not overlap a class of that day either; a shift that stays is checked against the other shifts only, as
    before (its conflicts with classes are counted by the plan)."""
    if event is not None:
        others = [(o.start_time, o.end_time) for o in plan.events if o.weekday == event.weekday and o.id != event.id]
    else:
        day = new_date or shift.work_date
        others = [(o.start_time, o.end_time) for o in plan.shifts if o.work_date == day and o.id != shift.id]
        if new_date is not None:
            others += [(o.start_time, o.end_time) for o in plan.events if o.weekday.index == day.weekday()]
    return any(start < to_minutes(o_end) and to_minutes(o_start) < end for o_start, o_end in others)
