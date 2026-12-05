"""Switching to another subgroup of a subject ("Pogrupis"): proposal, checks, comparison, accept (F-38..F-41)."""

from dataclasses import replace
from datetime import time

import pytest

from app.application.errors import RecommendationError
from app.application.ports import ProposedChange
from app.domain.entities import RecommendationStatus, RecommendationType, StudyEventType
from app.domain.weekday import Weekday
from app.infrastructure.ai import gemini_recommender
from app.infrastructure.ai.gemini_recommender import parse_proposals
from app.infrastructure.ai.gemini_schedule_recognizer import parse_events
from tests.test_recommendations import FROM, TO, WEEK, World, make_client, request, study

SWITCH = RecommendationType.SWITCH_GROUP
PRACTICAL = StudyEventType.PRACTICAL


class GroupWorld(World):
    """The usual week plus a Thursday lecture 08:00-09:00 and a practical of subgroup 1 (09:30-10:30) with the
    same practical of subgroup 2 (09:00-10:00) as an alternative: the 30 minute gap before it is not free time."""

    def __init__(self, *answers):
        super().__init__(*answers)
        self.schedules.add(1, None, FROM, TO, [
            study("Fizika", Weekday.THURSDAY, time(8, 0), time(9, 0)),
            replace(study("Tinklai", Weekday.THURSDAY, time(9, 30), time(10, 30), PRACTICAL), subgroup=1),
            replace(study("Tinklai", Weekday.THURSDAY, time(9, 0), time(10, 0), PRACTICAL), subgroup=2,
                    is_active=False),
        ])
        events = self.schedules.list_study_events(1, include_inactive=True)
        self.attended = next(e for e in events if e.subgroup == 1)
        self.other = next(e for e in events if e.subgroup == 2)


def switch(attended, other):
    return ProposedChange(SWITCH, attended.id, None, None, 999, "Mažiau tarpų.", other.id)


def test_an_inactive_class_is_not_part_of_the_week_but_is_an_alternative():
    world = GroupWorld()
    plan = world.service.week_plan(1, WEEK)
    assert world.other not in plan.events and plan.alternatives == [world.other]
    assert world.attended in plan.events


def test_the_agent_is_told_about_the_alternatives():
    world = GroupWorld([switch(GroupWorld().attended, GroupWorld().other)])
    request(world)
    [sent] = world.recommender.requests
    assert [a.id for a in sent.alternatives] == [world.other.id]


def test_a_switch_is_stored_with_the_effect_the_system_computed():
    world = GroupWorld()
    world.recommender.answers[:] = [[switch(world.attended, world.other)]]

    [created] = request(world)

    assert created.recommendation_type == SWITCH and created.switch_to_event_id == world.other.id
    assert (created.free_time_change, created.conflict_change) == (30, 0)


def test_accepting_swaps_the_attended_subgroup_and_updates_conflicts_and_calendar():
    world = GroupWorld()
    world.recommender.answers[:] = [[switch(world.attended, world.other)]]
    [created] = request(world)

    world.service.accept(1, created.id)

    events = {e.id: e for e in world.schedules.list_study_events(1, include_inactive=True)}
    assert events[world.attended.id].is_active is False and events[world.other.id].is_active is True
    assert world.changes == [1]
    assert world.repo.get(1, created.id).status == RecommendationStatus.ACCEPTED
    assert world.service.week_plan(1, WEEK).alternatives == [events[world.attended.id]]


@pytest.mark.parametrize("mutate", [
    lambda w: replace(w.other, subject_name="Kita"),                      # another subject
    lambda w: replace(w.other, event_type=StudyEventType.LECTURE),        # another type
    lambda w: replace(w.other, subgroup=1),                               # the same subgroup
    lambda w: replace(w.other, subgroup=0),                               # the whole stream
    lambda w: replace(w.other, start_time=time(8, 30), end_time=time(9, 30)),  # overlaps the Fizika lecture
    lambda w: replace(w.other, start_time=time(9, 30), end_time=time(10, 30)),  # the same time: no gain
])
def test_an_unsuitable_alternative_is_dropped(mutate):
    world = GroupWorld()
    world.schedules.events[1] = [mutate(world) if e.id == world.other.id else e for e in world.schedules.events[1]]
    world.recommender.answers[:] = [[switch(world.attended, world.other)]]
    with pytest.raises(RecommendationError) as exc:
        request(world)
    assert exc.value.code == RecommendationError.NOTHING_TO_SUGGEST


def test_the_comparison_shows_the_other_subgroup_after_the_change():
    world = GroupWorld()
    world.recommender.answers[:] = [[switch(world.attended, world.other)]]
    [created] = request(world)

    view = world.service.compare(1, created.id)

    assert view.item.switch_to.id == world.other.id
    assert view.day.event_after.subgroup == 2 and view.comparison.free_time_change == 30


def test_accepting_after_the_alternative_was_removed_is_refused():
    world = GroupWorld()
    world.recommender.answers[:] = [[switch(world.attended, world.other)]]
    [created] = request(world)
    world.schedules.events[1] = [e for e in world.schedules.events[1] if e.id != world.other.id]

    with pytest.raises(RecommendationError) as exc:
        world.service.accept(1, created.id)
    assert exc.value.code == RecommendationError.OUTDATED


def test_the_window_names_the_switch():
    world = GroupWorld()
    world.recommender.answers[:] = [[switch(world.attended, world.other)]]
    client = make_client(world)

    page = client.post("/recommendations/2026-11-16/request", data={"consent": "on"},
                       follow_redirects=True).get_data(as_text=True)

    assert "Pakeisti pogrupį" in page and "1 pogrupis" in page and "2 pogrupis" in page


# ----------------------------------------------------------------------------- the agent's answer

def test_a_switch_answer_is_parsed_and_checked_against_the_known_alternatives():
    answer = [{"type": "SWITCH_GROUP", "study_event_id": 1, "work_shift_id": None, "switch_to_event_id": 7,
               "free_time_change_min": 30, "reason": "x"}]
    [proposal] = parse_proposals(answer, {1}, set(), {7})
    assert proposal.recommendation_type == SWITCH and proposal.switch_to_event_id == 7
    for bad in (8, None, "7"):
        with pytest.raises(ValueError):
            parse_proposals([{**answer[0], "switch_to_event_id": bad}], {1}, set(), {7})


def test_the_prompt_offers_group_switching():
    assert "SWITCH_GROUP" in gemini_recommender._PROMPT and "alternatives" in gemini_recommender._PROMPT


# ----------------------------------------------------------------------------- recognition

def _entry(subject, subgroup, start="09:00"):
    return {"subject": subject, "event_type": "PRATYBOS", "day_of_week": "PIRMADIENIS", "start_time": start,
            "end_time": "15:00", "room": None, "is_mandatory": True, "week": None, "subgroup": subgroup}


def test_the_lowest_subgroup_is_attended_and_the_others_are_kept_as_alternatives():
    events = parse_events([_entry("Tinklai", 2, "11:00"), _entry("Tinklai", 1), _entry("Tinklai", 3, "13:00"),
                           _entry("Fizika", 0), _entry("Chemija", 2)])
    assert [(e.subject_name, e.subgroup, e.is_active) for e in events] == [
        ("Tinklai", 2, False), ("Tinklai", 1, True), ("Tinklai", 3, False), ("Fizika", 0, True), ("Chemija", 2, True),
    ]


def test_a_missing_subgroup_means_the_whole_stream_and_a_bad_one_is_refused():
    [event] = parse_events([{k: v for k, v in _entry("Fizika", 0).items() if k != "subgroup"}])
    assert event.subgroup == 0 and event.is_active
    for bad in (-1, "x", 10, True):
        with pytest.raises(ValueError):
            parse_events([_entry("Fizika", bad)])
