"""Jinja helpers for presentation only."""

from app.application.recommendation_service import RecommendationItem
from app.application.week_view_service import ConflictDetail
from app.domain.entities import RecommendationType, RecommendationStatus, StudyEventType, WeekPattern
from app.domain.free_time import FreeTimeBlock, from_minutes, to_minutes
from app.domain.weekday import Weekday

_EVENT_TYPE_LABELS = {
    StudyEventType.LECTURE: "paskaita",
    StudyEventType.PRACTICAL: "pratybos",
    StudyEventType.LABORATORY: "laboratorinis darbas",
}


_WEEK_PATTERN_LABELS = {
    WeekPattern.EVERY_WEEK: "kiekvieną savaitę",
    WeekPattern.WEEK_1: "1 savaitė",
    WeekPattern.WEEK_2: "2 savaitė",
}


def initials(name: str | None) -> str:
    """Up to two capital letters for the avatar."""
    letters = "".join(part[0] for part in (name or "").split()[:2])
    return (letters or "?").upper()


def plural_lt(count: int, one: str, few: str, many: str) -> str:
    """Pick the Lithuanian plural form for `count` (1 / 2-9 / 0, 10-20 and tens)."""
    last_two, last = count % 100, count % 10
    if last == 1 and last_two != 11:
        return one
    if 2 <= last <= 9 and not 11 <= last_two <= 19:
        return few
    return many


def event_type_label(event_type: StudyEventType) -> str:
    return _EVENT_TYPE_LABELS[event_type]


def local_datetime(value) -> str:
    """YYYY-MM-DD HH:MM in local time (N-29)."""
    return value.strftime("%Y-%m-%d %H:%M") if value else "—"


def week_pattern_label(pattern: WeekPattern) -> str:
    return _WEEK_PATTERN_LABELS[pattern]


def _minutes(value) -> int:
    return value.hour * 60 + value.minute


def timeline(detail: ConflictDetail) -> dict[str, float]:
    """Percent offsets/widths for the overlap bar: study event, overlap and work shift on one scale."""
    event, shift = detail.event, detail.shift
    start = min(_minutes(event.start_time), _minutes(shift.start_time))
    end = max(_minutes(event.end_time), _minutes(shift.end_time))
    span = max(end - start, 1)
    overlap_start = max(_minutes(event.start_time), _minutes(shift.start_time))
    overlap_end = min(_minutes(event.end_time), _minutes(shift.end_time))

    def pct(value: int) -> float:
        return round(value * 100 / span, 1)

    return {
        "event_left": pct(_minutes(event.start_time) - start),
        "event_width": pct(_minutes(event.end_time) - _minutes(event.start_time)),
        "shift_left": pct(_minutes(shift.start_time) - start),
        "shift_width": pct(_minutes(shift.end_time) - _minutes(shift.start_time)),
        "overlap_left": pct(overlap_start - start),
        "overlap_width": pct(overlap_end - overlap_start),
    }


# ---- Sprint 3: recommendations (F-38..F-42) ------------------------------------------------------------------

_STATUS_LABELS = {
    RecommendationStatus.PROPOSED: "Pasiūlyta",
    RecommendationStatus.ACCEPTED: "Priimta",
    RecommendationStatus.REJECTED: "Atmesta",
}


def signed(value: int, unit: str = "") -> str:
    """+90 min. / −65 min. / 0 min. (a real minus sign for negative values)."""
    text = f"+{value}" if value > 0 else f"−{-value}" if value < 0 else "0"
    return f"{text} {unit}".strip()


def status_label(status: RecommendationStatus) -> str:
    return _STATUS_LABELS[status]


def _hhmm(value) -> str:
    return value.strftime("%H:%M")


def recommendation_title(item: RecommendationItem) -> str:
    """"Išimti neprivalomą paskaitą" / "Perkelti darbo pamainą" ..."""
    remove = item.recommendation.recommendation_type == RecommendationType.REMOVE
    if item.recommendation.recommendation_type == RecommendationType.SWITCH_GROUP:
        return "Pakeisti pogrupį"
    if item.recommendation.work_shift_id is not None:
        if remove:
            return "Išimti darbo pamainą"  # a removal can only be an old proposal
        other_day = item.recommendation.new_date not in (None, item.shift.work_date if item.shift else None)
        return "Perkelti darbo pamainą į kitą dieną" if other_day else "Perkelti darbo pamainą"
    if remove:
        return "Praleisti neprivalomą paskaitą"
    return "Perkelti paskaitą"


def recommendation_target(item: RecommendationItem) -> str:
    """The lecture or shift the proposal refers to, e.g. "Duomenų bazės (pratybos): antradienis 10:15–11:45"."""
    if item.event is not None and item.switch_to is not None:
        event, other = item.event, item.switch_to
        return "{} ({}): {} pogrupis, {} {}–{} → {} pogrupis, {} {}–{}".format(
            event.subject_name, event_type_label(event.event_type),
            event.subgroup, event.weekday.label.lower(), _hhmm(event.start_time), _hhmm(event.end_time),
            other.subgroup, other.weekday.label.lower(), _hhmm(other.start_time), _hhmm(other.end_time),
        )
    if item.event is not None:
        event = item.event
        kind = event_type_label(event.event_type) + ("" if event.is_mandatory else ", neprivaloma")
        return "{} ({}): {} {}–{}".format(
            event.subject_name, kind, event.weekday.label.lower(), _hhmm(event.start_time), _hhmm(event.end_time)
        )
    if item.shift is not None:
        shift = item.shift
        return "{}: {} {} {}–{}".format(
            shift.workplace_name, shift.weekday.label.lower(), shift.work_date.isoformat(),
            _hhmm(shift.start_time), _hhmm(shift.end_time),
        )
    return "Įrašas nebeegzistuoja (pakeistas ar pašalintas)."


def recommendation_new_interval(item: RecommendationItem) -> str | None:
    """The new time of a proposed move, e.g. "12:00–13:30"; None for a removal."""
    record = item.event or item.shift
    start = item.recommendation.new_start_time
    if record is None or start is None:
        return None
    length = to_minutes(record.end_time) - to_minutes(record.start_time)
    interval = "{}–{}".format(_hhmm(start), _hhmm(from_minutes(to_minutes(start) + length)))
    new_date = item.recommendation.new_date
    if new_date is not None and item.shift is not None and new_date != item.shift.work_date:
        return "{} {} {}".format(Weekday.of_date(new_date).label.lower(), new_date.isoformat(), interval)
    return interval


def weekday_label(day) -> str:
    """The weekday of a date as shown to the user, e.g. "Ketvirtadienis 2026-12-03"."""
    return "{} {}".format(Weekday.of_date(day).label, day.isoformat())


def blocks_text(blocks: list[FreeTimeBlock]) -> str:
    """"2 blokai (750 min.)"."""
    return "{} {} ({} min.)".format(
        len(blocks), plural_lt(len(blocks), "blokas", "blokai", "blokų"), sum(b.duration_minutes for b in blocks)
    )
