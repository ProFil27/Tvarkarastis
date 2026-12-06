"""Recommendations: request, checks, comparison, accept and reject (F-38..F-42, N-24, N-52, N-54, US-18..US-20)."""

from datetime import date, time

import pytest

from app.application.errors import RecommendationError, ValidationFailed
from app.application.ports import ProposedChange
from app.application.recommendation_service import RecommendationService
from app.application.study_event_service import StudyEventService
from app.application.work_shift_service import WorkShiftService
from app.container import Services
from app.domain.entities import (
    AiRequestType,
    Conflict,
    RecommendationStatus,
    RecommendationType,
    StudyEvent,
    StudyEventType,
    WeekPattern,
)
from app.domain.weekday import Weekday
from app.web import create_app
from tests import fakes

FROM, TO = date(2026, 9, 1), date(2026, 12, 20)
WEEK = date(2026, 11, 16)  # a Monday
REMOVE, MOVE = RecommendationType.REMOVE, RecommendationType.MOVE


def study(subject, weekday, start, end, kind=StudyEventType.LECTURE, mandatory=True):
    return StudyEvent(None, subject, kind, weekday, start, end, "A1", mandatory, FROM, TO, WeekPattern.EVERY_WEEK)


def remove_event(event_id, claimed=999):
    return ProposedChange(REMOVE, event_id, None, None, claimed, "Neprivaloma.")


def remove_shift(shift_id):
    return ProposedChange(REMOVE, None, shift_id)


def move_event(event_id, start):
    return ProposedChange(MOVE, event_id, None, start)


def move_shift(shift_id, start):
    return ProposedChange(MOVE, None, shift_id, start)


class World:
    """The week of the design mock-up: a mandatory Monday lecture that overlaps a shift, an optional Tuesday
    practical, and a Wednesday shift. Free time: Mon 540 + Tue 750 + Wed 600 + 4 free days = 5250 min., 9 blocks."""

    def __init__(self, *answers, fail=False):
        self.schedules, self.shifts = fakes.FakeScheduleRepository(), fakes.FakeWorkShiftRepository()
        self.conflicts, self.repo = fakes.FakeConflictRepository(), fakes.FakeRecommendationRepository()
        self.ai_log, self.recommender = fakes.FakeAiRequestLog(), fakes.FakeRecommender(*answers, fail=fail)
        self.changes = []  # users whose data changed (what triggers the conflict search and the calendar update)
        self.schedules.add(1, None, FROM, TO, [
            study("Duomenų bazės", Weekday.MONDAY, time(8, 30), time(10, 0)),
            study("Duomenų bazės", Weekday.TUESDAY, time(10, 15), time(11, 45), StudyEventType.PRACTICAL, False),
        ])
        self.schedules.add(2, None, FROM, TO, [study("Svetimas", Weekday.TUESDAY, time(9, 0), time(10, 0))])
        self.shifts.add(1, "UAB Pavyzdys", WEEK, time(9, 0), time(13, 0))  # Monday, overlaps the lecture by 60 min.
        self.shifts.add(1, "UAB Pavyzdys", date(2026, 11, 18), time(14, 0), time(18, 0))  # Wednesday
        self.shifts.add(1, "UAB Pavyzdys", date(2026, 11, 25), time(9, 0), time(10, 0))  # next week: never sent
        self.service = RecommendationService(
            self.schedules, self.shifts, self.conflicts, self.repo, self.recommender, self.ai_log,
            StudyEventService(self.schedules, self.changes.append, today=lambda: date(2026, 11, 14)),
            WorkShiftService(self.shifts, self.changes.append),
        )

    @property
    def lecture(self):
        return next(e for e in self.schedules.list_study_events(1) if e.weekday == Weekday.MONDAY)

    @property
    def practical(self):
        return next(e for e in self.schedules.list_study_events(1) if e.weekday == Weekday.TUESDAY)

    def shift_on(self, day):
        return next(s for s in self.shifts.list_for_user(1) if s.work_date == day)


def request(world, consent=True):
    return world.service.request_recommendations(1, WEEK, consent)


# ----------------------------------------------------------------------------- requesting (F-38, N-54)

def test_the_week_has_the_free_time_of_the_mock_up():
    plan = World().service.week_plan(1, date(2026, 11, 18))  # any day of the week gives the same week
    assert plan.free_minutes() == 5250 and len(plan.free_blocks()) == 9 and len(plan.conflicts()) == 1


def test_nothing_is_sent_without_the_users_consent():
    world = World([remove_event(2)])
    with pytest.raises(RecommendationError) as exc:
        request(world, consent=False)
    assert exc.value.code == RecommendationError.CONSENT_REQUIRED
    assert world.recommender.requests == [] and world.ai_log.requests == []


def test_only_the_selected_weeks_data_of_this_user_is_sent_to_the_agent():
    world = World([])
    world.conflicts.active[1] = [Conflict(1, 1, 1, 60)]
    with pytest.raises(RecommendationError):
        request(world)

    [sent] = world.recommender.requests
    assert sent.week_start == WEEK
    assert {e.subject_name for e in sent.events} == {"Duomenų bazės"} and len(sent.events) == 2  # not the other user's
    assert [s.work_date for s in sent.shifts] == [WEEK, date(2026, 11, 18)]  # not next week's shift
    assert [(c.study_event_id, c.work_shift_id) for c in sent.conflicts] == [(1, 1)]
    assert len(sent.free_blocks) == 9 and sent.rejected == []


def test_a_valid_proposal_is_stored_with_numbers_the_system_computed_itself():
    world = World([remove_event(2, claimed=999)])  # the agent claims 999 minutes

    [created] = request(world)

    assert created.id is not None and created.status == RecommendationStatus.PROPOSED
    assert (created.recommendation_type, created.study_event_id, created.week_start) == (REMOVE, 2, WEEK)
    assert (created.free_time_change, created.conflict_change) == (90, 0)  # 750 -> 840 minutes on Tuesday
    assert created.explanation == "Neprivaloma."
    assert world.repo.list_for_week(1, WEEK) == [created]
    assert world.ai_log.requests == [{"type": AiRequestType.RECOMMENDATION, "attempts": 1, "error": None}]


def test_a_proposal_that_removes_a_conflict_is_kept_even_if_it_costs_free_time():
    world = World([move_shift(1, time(10, 0))])  # Monday shift 10:00-14:00 no longer overlaps the lecture

    [created] = request(world)

    assert (created.free_time_change, created.conflict_change) == (-60, -1)


@pytest.mark.parametrize(
    "bad",
    [
        remove_event(1),  # the Monday lecture is mandatory (F-39)
        move_event(2, time(21, 0)),  # would end at 22:30, after DAY_END
        move_event(2, time(7, 0)),  # starts before DAY_START
        move_event(2, time(10, 15)),  # the same time: nothing changes
        move_shift(2, time(15, 0)),  # moves the Wednesday shift: no more free time, no fewer conflicts
        remove_event(99),  # unknown study event
        remove_shift(99),  # unknown work shift
        remove_shift(2),  # a work shift is never removed, even if that would give the most free time
        remove_shift(1),  # not even one that conflicts with a lecture
        move_shift(1, time(12, 0)),  # 180 min. later: a work shift may only be changed slightly (at most 120 min.)
        move_shift(1, time(6, 30)),  # 150 min. earlier (and before DAY_START)
    ],
)
def test_proposals_that_break_the_rules_are_dropped(bad):
    world = World([bad, remove_event(2)])  # one good proposal remains

    created = request(world)

    assert [(r.recommendation_type, r.study_event_id) for r in created] == [(REMOVE, 2)]
    assert len(world.repo.items) == 1


def test_a_proposal_that_creates_a_new_conflict_is_dropped():
    world = World([move_event(2, time(15, 30))])
    world.shifts.add(1, "Kita darbovietė", date(2026, 11, 17), time(15, 0), time(17, 0))  # Tuesday afternoon

    with pytest.raises(RecommendationError) as exc:
        request(world)

    assert exc.value.code == RecommendationError.NOTHING_TO_SUGGEST and world.repo.items == {}


def test_a_proposal_that_lands_on_another_study_event_is_dropped():
    world = World([move_event(2, time(8, 45))])
    world.schedules.add_event(1, study("Algoritmai", Weekday.TUESDAY, time(8, 0), time(10, 0)), FROM, TO)
    with pytest.raises(RecommendationError):
        request(world)  # 08:45-10:15 overlaps the new Tuesday lecture


def test_identical_proposals_are_kept_once_and_at_most_three_are_stored():
    world = World([remove_event(2), remove_event(2), move_shift(1, time(10, 0)), remove_shift(2), remove_shift(1),
                   move_shift(1, time(11, 0)), move_shift(1, time(10, 30))])

    created = request(world)

    assert len(created) == 3 and [r.study_event_id or r.work_shift_id for r in created] == [2, 1, 1]


def test_asking_again_does_not_repeat_a_proposal_that_is_still_open():
    world = World([remove_event(2)])
    request(world)
    with pytest.raises(RecommendationError) as exc:
        request(world)
    assert exc.value.code == RecommendationError.NOTHING_TO_SUGGEST and len(world.repo.items) == 1


def test_a_failed_request_changes_nothing_and_tells_the_user(caplog):
    world = World(fail=True)
    before = (world.schedules.list_study_events(1), world.shifts.list_for_user(1))

    with pytest.raises(RecommendationError) as exc:
        request(world)

    assert exc.value.code == RecommendationError.FAILED  # N-52
    assert world.repo.items == {} and (world.schedules.list_study_events(1), world.shifts.list_for_user(1)) == before
    assert world.ai_log.requests[0]["attempts"] == 3 and world.ai_log.requests[0]["error"]
    assert world.changes == []


def test_a_week_without_data_has_nothing_to_suggest():
    world = World([remove_event(2)])
    with pytest.raises(RecommendationError) as exc:
        world.service.request_recommendations(1, date(2027, 1, 4), True)  # after the schedule ended
    assert exc.value.code == RecommendationError.NOTHING_TO_SUGGEST and world.recommender.requests == []


# ----------------------------------------------------------------------------- comparing (F-42, US-20)

def test_the_comparison_shows_the_day_and_the_totals_before_and_after_and_changes_nothing():
    world = World([remove_event(2)])
    [created] = request(world)
    before = (world.schedules.list_study_events(1), world.shifts.list_for_user(1))

    view = world.service.compare(1, created.id)

    c = view.comparison
    assert (c.free_minutes_before, c.free_minutes_after, c.free_time_change) == (5250, 5340, 90)
    assert (c.blocks_before, c.blocks_after, c.conflicts_before, c.conflicts_after) == (9, 8, 1, 1)
    day = view.day
    assert day.day == date(2026, 11, 17)
    assert [(b.start, b.end) for b in day.free_blocks_before] == [
        (time(8, 0), time(10, 15)), (time(11, 45), time(22, 0))]
    assert [(b.start, b.end) for b in day.free_blocks_after] == [(time(8, 0), time(22, 0))]
    assert day.event_before is not None and day.event_after is None  # removed
    assert (world.schedules.list_study_events(1), world.shifts.list_for_user(1)) == before
    assert world.repo.get(1, created.id).status == RecommendationStatus.PROPOSED and world.changes == []


def test_the_comparison_of_a_move_shows_the_new_time():
    world = World([move_shift(1, time(10, 0))])
    [created] = request(world)

    view = world.service.compare(1, created.id)

    assert (view.comparison.conflicts_before, view.comparison.conflicts_after) == (1, 0)
    assert (view.day.shift_after.start_time, view.day.shift_after.end_time) == (time(10, 0), time(14, 0))


def test_a_recommendation_of_another_user_cannot_be_compared_or_changed():
    world = World([remove_event(2)])
    [created] = request(world)
    for action in (world.service.compare, world.service.accept):
        with pytest.raises(RecommendationError) as exc:
            action(2, created.id)
        assert exc.value.code == RecommendationError.NOT_FOUND
    with pytest.raises(RecommendationError):
        world.service.reject(2, created.id, "", False)
    assert world.repo.get(1, created.id).status == RecommendationStatus.PROPOSED


# ----------------------------------------------------------------------------- accepting (F-40, US-19)

def test_accepting_removes_the_lecture_and_triggers_the_conflict_search_and_calendar_update():
    world = World([remove_event(2)])
    [created] = request(world)
    assert world.changes == []  # asking for a proposal changes nothing (N-24)

    world.service.accept(1, created.id)

    assert [e.weekday for e in world.schedules.list_study_events(1)] == [Weekday.MONDAY]
    assert world.repo.get(1, created.id).status == RecommendationStatus.ACCEPTED
    assert world.changes == [1]  # the same hook as after a manual edit: conflicts again, then Google Calendar


def test_accepting_a_move_of_a_shift_keeps_its_length_and_makes_it_an_exception_of_its_series():
    world = World([move_shift(1, time(10, 0))])
    [created] = request(world)

    world.service.accept(1, created.id)

    moved = world.shift_on(WEEK)
    assert (moved.start_time, moved.end_time) == (time(10, 0), time(14, 0)) and moved.work_date == WEEK
    assert world.changes == [1]


TUESDAY, WEDNESDAY = date(2026, 11, 17), date(2026, 11, 18)


def test_one_request_can_cover_the_following_weeks_each_with_its_own_agent_call():
    world = World([move_shift(1, time(10, 0))], [remove_event(2)])  # week 2: skip the optional practical
    created = world.service.request_recommendations(1, WEEK, True, weeks=2)

    assert [r.week_start for r in created] == [WEEK, date(2026, 11, 23)]
    assert [req.week_start for req in world.recommender.requests] == [WEEK, date(2026, 11, 23)]


def test_when_the_agent_only_repeats_a_rejected_proposal_it_is_asked_once_more():
    world = World([move_shift(1, time(10, 0))], [move_shift(1, time(10, 0))], [remove_event(2)])
    [first] = request(world)
    world.service.reject(1, first.id, "Šio laiko nenoriu.", consent=False)

    [new] = request(world)  # the agent repeats the rejected move, then answers again after being told

    assert (new.recommendation_type, new.study_event_id) == (REMOVE, 2) and len(world.recommender.requests) == 3
    told = world.recommender.requests[2].rejected  # the dropped repeat is sent as a rejected proposal
    assert len(told) == 2 and "DIFFERENT" in told[1].notes


def test_a_week_with_nothing_to_propose_is_skipped_when_another_week_gave_proposals():
    world = World([move_shift(1, time(10, 0))], [])  # the second week: the agent has nothing
    created = world.service.request_recommendations(1, WEEK, True, weeks=2)
    assert [r.week_start for r in created] == [WEEK]


def test_when_no_week_gives_proposals_the_error_is_reported():
    world = World([])
    with pytest.raises(RecommendationError) as exc:
        world.service.request_recommendations(1, WEEK, True, weeks=2)
    assert exc.value.code == RecommendationError.NOTHING_TO_SUGGEST


def move_shift_to(shift_id, day, start):
    return ProposedChange(MOVE, None, shift_id, start, new_date=day)


def test_a_shift_that_cannot_be_moved_on_its_day_is_moved_to_another_day_and_accepted():
    world = World([move_shift_to(1, TUESDAY, time(12, 0))])  # Monday 09:00-13:00 -> Tuesday 12:00-16:00
    [created] = request(world)
    assert created.new_date == TUESDAY and created.conflict_change == -1  # the conflict with the lecture is gone

    world.service.accept(1, created.id)

    moved = world.shift_on(TUESDAY)
    assert moved.id == 1 and (moved.start_time, moved.end_time) == (time(12, 0), time(16, 0))
    assert not any(s.work_date == WEEK for s in world.shifts.list_for_user(1))
    assert world.changes == [1]


@pytest.mark.parametrize("day, start", [
    (WEDNESDAY, time(15, 0)),            # overlaps the other shift of that day
    (date(2026, 11, 25), time(9, 0)),    # another week
    (TUESDAY, time(10, 0)),              # overlaps the Tuesday class of that day
    (TUESDAY, time(20, 0)),              # ends after DAY_END
])
def test_a_move_to_another_day_that_overlaps_something_or_leaves_the_week_is_refused(day, start):
    world = World([move_shift_to(1, day, start)])
    with pytest.raises(RecommendationError) as exc:
        request(world)
    assert exc.value.code == RecommendationError.NOTHING_TO_SUGGEST


def test_a_lecture_can_never_change_its_day():
    world = World([ProposedChange(MOVE, 2, None, time(11, 0), new_date=WEDNESDAY)])
    with pytest.raises(RecommendationError):
        request(world)


def test_accepting_a_move_of_a_lecture_changes_only_its_time():
    world = World([move_event(2, time(11, 0))])
    world.shifts.add(1, "Kita darbovietė", date(2026, 11, 17), time(12, 30), time(14, 0))  # Tuesday
    [created] = request(world)
    assert created.free_time_change == 45  # the 45 minute gap before the shift is absorbed (it was too short)

    world.service.accept(1, created.id)

    practical = world.practical
    assert (practical.start_time, practical.end_time) == (time(11, 0), time(12, 30))
    assert (practical.subject_name, practical.room, practical.is_mandatory) == ("Duomenų bazės", "A1", False)


def test_a_proposal_that_no_longer_fits_the_schedule_is_not_applied():
    world = World([remove_event(2)])
    [created] = request(world)
    world.schedules.remove_event(1, 2)  # the user deleted the practical in the meantime

    with pytest.raises(RecommendationError) as exc:
        world.service.accept(1, created.id)

    assert exc.value.code == RecommendationError.OUTDATED
    assert world.repo.get(1, created.id).status == RecommendationStatus.PROPOSED and world.changes == []


def test_a_proposal_can_be_accepted_only_once():
    world = World([remove_event(2)])
    [created] = request(world)
    world.service.accept(1, created.id)
    with pytest.raises(RecommendationError) as exc:
        world.service.accept(1, created.id)
    assert exc.value.code == RecommendationError.NOT_PROPOSED and world.changes == [1]


# ----------------------------------------------------------------------------- rejecting (F-41, US-19)

def test_rejecting_saves_the_notes_changes_nothing_and_asks_for_a_new_proposal_with_them():
    world = World([remove_event(2)], [move_shift(1, time(10, 0)), remove_event(2)])
    [first] = request(world)

    [new] = world.service.reject(1, first.id, "  Šių pratybų norėčiau neišimti.  ", consent=True)

    rejected = world.repo.get(1, first.id)
    assert rejected.status == RecommendationStatus.REJECTED and rejected.notes == "Šių pratybų norėčiau neišimti."
    assert len(world.schedules.list_study_events(1)) == 2 and world.changes == []  # the schedule is untouched
    sent = world.recommender.requests[1]  # the agent got the rejected proposal and the notes
    assert [(r.study_event_id, r.notes) for r in sent.rejected] == [(2, "Šių pratybų norėčiau neišimti.")]
    assert (new.recommendation_type, new.work_shift_id) == (MOVE, 1)  # the rejected one is not proposed again
    assert [r.status for r in world.repo.list_for_week(1, WEEK)] == [
        RecommendationStatus.REJECTED, RecommendationStatus.PROPOSED]


def test_a_plain_new_request_after_a_rejection_still_sends_the_rejected_proposals_and_notes():
    world = World([remove_event(2)], [move_shift(1, time(10, 0)), remove_event(2)])
    [first] = request(world)
    world.service.reject(1, first.id, "Tuo laiku negaliu dirbti.", consent=False)

    request(world)  # the user asks again with the button instead of the rejection form

    sent = world.recommender.requests[-1]
    assert [(r.study_event_id, r.notes) for r in sent.rejected] == [(2, "Tuo laiku negaliu dirbti.")]


def test_rejecting_without_consent_sends_nothing_to_the_agent():
    world = World([remove_event(2)])
    [first] = request(world)

    assert world.service.reject(1, first.id, "", consent=False) == []

    assert world.repo.get(1, first.id).status == RecommendationStatus.REJECTED and len(world.recommender.requests) == 1


def test_notes_are_limited_to_500_characters():
    world = World([remove_event(2)])
    [first] = request(world)

    with pytest.raises(ValidationFailed) as exc:
        world.service.reject(1, first.id, "x" * 501, consent=True)

    assert exc.value.errors == {"notes": "too_long"}
    assert world.repo.get(1, first.id).status == RecommendationStatus.PROPOSED
    world.service.reject(1, first.id, "x" * 500, consent=False)  # exactly 500 is fine


def test_a_failing_new_request_still_keeps_the_rejection():
    world = World([remove_event(2)])
    [first] = request(world)
    world.recommender.fail = True

    with pytest.raises(RecommendationError) as exc:
        world.service.reject(1, first.id, "Ne.", consent=True)

    assert exc.value.code == RecommendationError.FAILED
    assert world.repo.get(1, first.id).status == RecommendationStatus.REJECTED


# ----------------------------------------------------------------------------- the window

def make_client(world):
    services = Services(recommendations=world.service)
    client = create_app(services=services).test_client()
    with client.session_transaction() as session:
        session["user_id"] = 1
    return client


def test_the_window_requires_login():
    assert create_app(services=Services()).test_client().get("/recommendations/").status_code == 302


def test_the_window_asks_for_consent_and_shows_the_proposal_with_its_effect():
    world = World([remove_event(2)])
    client = make_client(world)
    url = "/recommendations/2026-11-16"

    assert "Rekomendacijų nėra" in client.get(url).get_data(as_text=True)
    refused = client.post(url + "/request", data={}, follow_redirects=True).get_data(as_text=True)
    assert "patvirtinkite sutikimą" in refused and world.recommender.requests == []

    page = client.post(url + "/request", data={"consent": "on"}, follow_redirects=True).get_data(as_text=True)

    assert "Pasiūlymas 1 · Praleisti neprivalomą paskaitą" in page
    assert "Duomenų bazės (pratybos, neprivaloma): antradienis 10:15–11:45" in page
    assert "+90 min." in page and "Laisvo laiko pokytis" in page and "Konfliktų pokytis" in page
    assert "Pasiūlyta" in page and "Pastabos (atmetant)" in page
    assert all(word in page for word in ("Palyginti", "Priimti", "Atmesti"))
    assert "2026-11-16 – 2026-11-22" in page


def test_the_comparison_window_shows_before_and_after():
    world = World([remove_event(2)])
    client = make_client(world)
    client.post("/recommendations/2026-11-16/request", data={"consent": "on"})

    page = client.get("/recommendations/2026-11-16?compare=1").get_data(as_text=True)

    assert "Palyginimas: prieš ir po" in page and "praleista" in page
    assert "2 blokai (750 min.)" in page and "1 blokas (840 min.)" in page
    assert "Laisvas laikas: 5250 → 5340 min." in page and "Laisvo laiko blokų: 9 → 8" in page
    assert "Konfliktų: 1 → 1" in page
    assert len(world.schedules.list_study_events(1)) == 2  # comparing changes nothing


def test_accepting_and_rejecting_in_the_window():
    world = World([remove_event(2)], [move_shift(1, time(10, 0))])
    client = make_client(world)
    client.post("/recommendations/2026-11-16/request", data={"consent": "on"})

    rejected = client.post("/recommendations/1/reject", data={"week": "2026-11-16", "notes": "Ne, ačiū."},
                           follow_redirects=True).get_data(as_text=True)
    assert "Rekomendacija atmesta." in rejected and "Atmesta" in rejected and "Ne, ačiū." in rejected
    assert "Pasiūlymas 2 · Perkelti darbo pamainą" in rejected

    accepted = client.post("/recommendations/2/accept", data={"week": "2026-11-16"},
                           follow_redirects=True).get_data(as_text=True)
    assert "Rekomendacija priimta." in accepted and "Priimta" in accepted
    assert world.shift_on(WEEK).start_time == time(10, 0)

    again = client.post("/recommendations/2/accept", data={"week": "2026-11-16"}, follow_redirects=True)
    assert "jau priimta arba atmesta" in again.get_data(as_text=True)


def test_a_failed_request_shows_the_message_and_keeps_the_page_usable():
    world = World(fail=True)
    page = make_client(world).post("/recommendations/2026-11-16/request", data={"consent": "on"},
                                   follow_redirects=True).get_data(as_text=True)
    assert "Rekomendacijų nepavyko gauti. Bandykite dar kartą." in page and "Gauti rekomendacijų" in page


def test_a_shift_moved_by_exactly_the_limit_is_still_accepted():
    world = World([move_shift(1, time(11, 0))])  # the Monday shift 09:00-13:00 two hours later
    [created] = request(world)
    assert created.work_shift_id == 1 and created.new_start_time == time(11, 0)
