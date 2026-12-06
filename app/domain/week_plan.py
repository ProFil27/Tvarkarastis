"""One week of the schedule as plain data, and the before / after comparison of a proposed change (F-36, F-39, F-42).

Everything here is computed by fixed rules (no AI): the system recomputes the effect of every AI proposal itself
instead of trusting the numbers the AI returned.
"""

from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from app.domain.academic_week import pattern_applies
from app.domain.entities import Recommendation, RecommendationType, StudyEvent, WorkShift
from app.domain.free_time import (
    DEFAULT_FREE_TIME,
    FreeTimeBlock,
    FreeTimeConfig,
    from_minutes,
    free_blocks,
    to_minutes,
)
from app.domain.overlap import overlap_minutes
from app.domain.weekday import Weekday


def runs_in_week(event: StudyEvent, week_start: date) -> bool:
    """A study event repeats weekly (or on week 1 / week 2 only) inside the validity period of its schedule."""
    day = week_start + timedelta(days=event.weekday.index)
    if event.valid_from is not None and day < event.valid_from:
        return False
    if event.valid_to is not None and day > event.valid_to:
        return False
    return pattern_applies(event.week_pattern, day)


@dataclass(frozen=True)
class WeekPlan:
    """The study events that take place in one week and the work shifts of that week."""

    week_start: date
    events: list[StudyEvent] = field(default_factory=list)
    shifts: list[WorkShift] = field(default_factory=list)
    alternatives: list[StudyEvent] = field(default_factory=list)  # classes of other subgroups the student could attend

    def conflicts(self) -> dict[tuple[int, int], int]:
        """(study event id, work shift id) -> overlap minutes for every pair that overlaps (N-09)."""
        found = {}
        for event in self.events:
            for shift in self.shifts:
                minutes = overlap_minutes(event, shift)
                if minutes > 0:
                    found[(event.id, shift.id)] = minutes
        return found

    def free_blocks(self, config: FreeTimeConfig = DEFAULT_FREE_TIME) -> list[FreeTimeBlock]:
        """The free time blocks of the seven days (F-36)."""
        blocks = []
        for weekday in Weekday:
            day = self.week_start + timedelta(days=weekday.index)
            busy = [(e.start_time, e.end_time) for e in self.events if e.weekday == weekday]
            busy += [(s.start_time, s.end_time) for s in self.shifts if s.work_date == day]
            blocks += free_blocks(day, busy, config)
        return blocks

    def free_minutes(self, config: FreeTimeConfig = DEFAULT_FREE_TIME) -> int:
        return sum(block.duration_minutes for block in self.free_blocks(config))

    def with_change(self, recommendation: Recommendation) -> "WeekPlan":
        """The plan as it would be after the user accepted `recommendation` (nothing is stored)."""
        if recommendation.recommendation_type == RecommendationType.SWITCH_GROUP:
            target = next((a for a in self.alternatives if a.id == recommendation.switch_to_event_id), None)
            events = [target if e.id == recommendation.study_event_id and target else e for e in self.events]
            alternatives = [a for a in self.alternatives if a is not target]
            return WeekPlan(self.week_start, events, list(self.shifts), alternatives)
        removing = recommendation.recommendation_type == RecommendationType.REMOVE
        events = []
        for event in self.events:
            if event.id != recommendation.study_event_id:
                events.append(event)
            elif not removing:
                length = to_minutes(event.end_time) - to_minutes(event.start_time)
                start = to_minutes(recommendation.new_start_time)
                events.append(
                    replace(event, start_time=recommendation.new_start_time, end_time=from_minutes(start + length))
                    if start + length < 24 * 60
                    else event  # cannot be placed inside the day; the proposal is rejected by the checks
                )
        shifts = []
        for shift in self.shifts:
            if shift.id != recommendation.work_shift_id:
                shifts.append(shift)
            elif not removing:
                length = to_minutes(shift.end_time) - to_minutes(shift.start_time)
                start = to_minutes(recommendation.new_start_time)
                shifts.append(
                    replace(
                        shift,
                        work_date=recommendation.new_date or shift.work_date,
                        start_time=recommendation.new_start_time,
                        end_time=from_minutes(start + length),
                    )
                    if start + length < 24 * 60
                    else shift
                )
        return WeekPlan(self.week_start, events, shifts, list(self.alternatives))


@dataclass(frozen=True)
class ScheduleComparison:
    """Before and after a proposed change: free minutes, number of free time blocks, number of conflicts (F-42)."""

    before: WeekPlan
    after: WeekPlan
    free_minutes_before: int
    free_minutes_after: int
    blocks_before: int
    blocks_after: int
    conflicts_before: int
    conflicts_after: int

    @property
    def free_time_change(self) -> int:
        return self.free_minutes_after - self.free_minutes_before

    @property
    def conflict_change(self) -> int:
        return self.conflicts_after - self.conflicts_before

    @classmethod
    def of(cls, before: WeekPlan, after: WeekPlan, config: FreeTimeConfig = DEFAULT_FREE_TIME) -> "ScheduleComparison":
        return cls(
            before,
            after,
            before.free_minutes(config),
            after.free_minutes(config),
            len(before.free_blocks(config)),
            len(after.free_blocks(config)),
            len(before.conflicts()),
            len(after.conflicts()),
        )
