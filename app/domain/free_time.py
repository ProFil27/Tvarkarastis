"""Free time blocks of a day (F-36, N-50).

A free time block is a gap between DAY_START and DAY_END in which there is neither a study event nor a work
shift and which lasts at least FREE_TIME_MIN_MINUTES. Busy intervals that touch or overlap count as one.
"""

from dataclasses import dataclass
from datetime import date, time

from app.domain.rules import DEFAULT_DAY_END, DEFAULT_DAY_START, DEFAULT_FREE_TIME_MIN_MINUTES


def parse_hhmm(value: str) -> time:
    """"08:00" -> time(8, 0). Raises ValueError for anything else."""
    hours, minutes = value.strip().split(":")
    return time(int(hours), int(minutes))


def to_minutes(value: time) -> int:
    return value.hour * 60 + value.minute


def from_minutes(value: int) -> time:
    return time(value // 60, value % 60)


@dataclass(frozen=True)
class FreeTimeConfig:
    """DAY_START, DAY_END and FREE_TIME_MIN_MINUTES (set in the configuration file, N-50)."""

    day_start: time = time(8, 0)
    day_end: time = time(22, 0)
    min_minutes: int = DEFAULT_FREE_TIME_MIN_MINUTES

    def __post_init__(self) -> None:
        if to_minutes(self.day_end) <= to_minutes(self.day_start):
            raise ValueError("DAY_END must be later than DAY_START.")
        if self.min_minutes < 1:
            raise ValueError("FREE_TIME_MIN_MINUTES must be at least 1.")

    @classmethod
    def from_text(cls, day_start: str, day_end: str, min_minutes: str | int) -> "FreeTimeConfig":
        try:
            return cls(parse_hhmm(day_start), parse_hhmm(day_end), int(min_minutes))
        except ValueError as exc:
            raise RuntimeError(
                "DAY_START and DAY_END must look like '08:00' (DAY_END later), FREE_TIME_MIN_MINUTES must be a "
                f"positive whole number: {exc}"
            )


DEFAULT_FREE_TIME = FreeTimeConfig(parse_hhmm(DEFAULT_DAY_START), parse_hhmm(DEFAULT_DAY_END))


@dataclass(frozen=True)
class FreeTimeBlock:
    """A gap of free time on one date (a structural class of the data model)."""

    day: date
    start: time
    end: time

    @property
    def duration_minutes(self) -> int:
        return to_minutes(self.end) - to_minutes(self.start)


def free_blocks(
    day: date, busy: list[tuple[time, time]], config: FreeTimeConfig = DEFAULT_FREE_TIME
) -> list[FreeTimeBlock]:
    """The free time blocks of `day`, in time order. `busy` holds (start, end) of every study event and shift."""
    window_start, window_end = to_minutes(config.day_start), to_minutes(config.day_end)
    merged: list[list[int]] = []
    for start, end in sorted((to_minutes(s), to_minutes(e)) for s, e in busy):
        start, end = max(start, window_start), min(end, window_end)  # only the part inside the day counts
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:  # overlapping or touching: one busy interval
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])

    blocks, cursor = [], window_start
    for start, end in merged + [[window_end, window_end]]:
        if start - cursor >= config.min_minutes:
            blocks.append(FreeTimeBlock(day, from_minutes(cursor), from_minutes(start)))
        cursor = max(cursor, end)
    return blocks
