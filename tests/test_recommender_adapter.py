"""AI agent 2 (recommendations) behind a stub client: answer validation, 3 attempts, data sent (N-52, N-54)."""

import json
from datetime import date, datetime, time

import pytest

from app.application.errors import RecommendationFailed
from app.application.ports import RecommendationRequest
from app.domain.entities import (DetectedConflict, Recommendation, RecommendationStatus, RecommendationType,
                                 StudyEvent, StudyEventType, WorkShift)
from app.domain.free_time import DEFAULT_FREE_TIME
from app.domain.weekday import Weekday
from app.infrastructure.ai import gemini_recommender
from app.infrastructure.ai.gemini_recommender import ScheduleRecommendationAgent, parse_proposals

MONDAY = date(2026, 12, 7)


class StubClient:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.prompts = []

    def generate_json(self, contents):
        self.prompts.append(contents)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    real = gemini_recommender.call_with_retries
    monkeypatch.setattr(gemini_recommender, "call_with_retries", lambda op: real(op, sleep=lambda _: None))


def make_request(rejected=()):
    event = StudyEvent(1, "Matematika", StudyEventType.LECTURE, Weekday.MONDAY, time(9), time(10, 30), "A1", True)
    shift = WorkShift(2, "Kavinė", MONDAY, time(10), time(14))
    conflicts = [DetectedConflict(1, 2, 30)]
    return RecommendationRequest(MONDAY, [event], [shift], conflicts, [], DEFAULT_FREE_TIME, list(rejected))


def test_valid_answer_becomes_proposals():
    stub = StubClient([{"type": "MOVE", "study_event_id": None, "work_shift_id": 2, "new_start": "11:00",
                        "free_time_change_min": 30, "reason": " Pamaina vėliau. "},
                       {"type": "REMOVE", "study_event_id": None, "work_shift_id": 2, "new_start": None,
                        "free_time_change_min": 240}])

    result = ScheduleRecommendationAgent(stub).recommend(make_request())

    assert result.attempts == 1 and len(result.proposals) == 2
    first = result.proposals[0]
    assert first.recommendation_type == RecommendationType.MOVE and first.work_shift_id == 2
    assert first.new_start_time == time(11, 0)
    assert first.explanation == "Pamaina vėliau." and result.proposals[1].new_start_time is None


def test_an_empty_array_means_nothing_to_propose():
    assert ScheduleRecommendationAgent(StubClient([])).recommend(make_request()).proposals == []


@pytest.mark.parametrize("bad", [
    {"not": "a list"},
    ["text"],
    [{"type": "DELETE", "work_shift_id": 2}],
    [{"type": "REMOVE", "study_event_id": 1, "work_shift_id": 2}],  # both set
    [{"type": "REMOVE"}],  # none set
    [{"type": "REMOVE", "work_shift_id": 99}],  # unknown id
    [{"type": "REMOVE", "study_event_id": 99}],
    [{"type": "REMOVE", "work_shift_id": "2"}],
    [{"type": "MOVE", "work_shift_id": 2}],  # no new_start
    [{"type": "MOVE", "work_shift_id": 2, "new_start": "25:99"}],
    [{"type": "MOVE", "work_shift_id": 2, "new_start": "soon"}],
    [{"type": "REMOVE", "work_shift_id": 2, "free_time_change_min": "lots"}],
    [{"type": "REMOVE", "work_shift_id": 2, "free_time_change_min": True}],
])
def test_a_malformed_answer_is_refused(bad):
    with pytest.raises(ValueError):
        parse_proposals(bad, {1}, {2})


def test_the_agent_retries_a_bad_answer_and_accepts_a_later_good_one():
    good = [{"type": "REMOVE", "work_shift_id": 2, "free_time_change_min": 240}]
    stub = StubClient(RuntimeError("503"), [{"type": "MOVE"}], good)

    result = ScheduleRecommendationAgent(stub).recommend(make_request())

    assert result.attempts == 3 and len(stub.prompts) == 3 and len(result.proposals) == 1


def test_three_failed_attempts_end_with_recommendation_failed():
    stub = StubClient(RuntimeError("503"), RuntimeError("503"), RuntimeError("503"))

    with pytest.raises(RecommendationFailed) as exc:
        ScheduleRecommendationAgent(stub).recommend(make_request())

    assert exc.value.attempts == 3 and len(stub.prompts) == 3  # N-52


def test_the_prompt_holds_only_the_week_data_and_the_notes_of_rejected_proposals():
    rejected = Recommendation(5, 1, MONDAY, RecommendationType.MOVE, None, 2, time(12), 30, 0,
                              RecommendationStatus.REJECTED, "Po 12 val. negaliu", None, datetime(2026, 12, 1))
    stub = StubClient([])
    ScheduleRecommendationAgent(stub).recommend(make_request([rejected]))

    prompt = stub.prompts[0]
    data = json.loads(prompt[prompt.index("Data:") + len("Data:"):])
    assert data["week"] == "2026-12-07" and data["day_start"] == "08:00" and data["day_end"] == "22:00"
    assert data["study_events"][0]["mandatory"] is True and data["work_shifts"][0]["date"] == "2026-12-07"
    assert data["conflicts"] == [{"study_event_id": 1, "work_shift_id": 2, "overlap_minutes": 30}]
    assert data["rejected"][0]["notes"] == "Po 12 val. negaliu" and data["rejected"][0]["new_start"] == "12:00"
    assert "@" not in prompt  # no personal data (e-mail, password) is sent


def test_without_rejected_proposals_the_prompt_has_no_rejected_section():
    stub = StubClient([])
    ScheduleRecommendationAgent(stub).recommend(make_request())
    assert '"rejected"' not in stub.prompts[0].split("Data:")[1]


def test_the_prompt_forbids_removing_shifts_and_limits_moves_to_a_slight_change():
    stub = StubClient([])
    ScheduleRecommendationAgent(stub).recommend(make_request())

    rules = stub.prompts[0].split("Data:")[0]
    assert "NEVER" in rules and "removed" in rules and "at most 120 minutes" in rules
    assert '"mandatory": false' in rules and "Do not move classes" in rules


def test_each_shift_lists_the_start_times_that_cause_no_overlap():
    stub = StubClient([])
    ScheduleRecommendationAgent(stub).recommend(make_request())
    data = json.loads(stub.prompts[0].split("Data:")[1])
    # class 09:00-10:30; the 4 h shift may start at most 120 min from 10:00 and must not touch the class
    assert data["work_shifts"][0]["allowed_new_starts"] == ["10:30-12:00"]


def test_each_shift_lists_the_other_days_of_the_week_it_fits_into():
    stub = StubClient([])
    ScheduleRecommendationAgent(stub).recommend(make_request())
    data = json.loads(stub.prompts[0].split("Data:")[1])
    other = data["work_shifts"][0]["allowed_other_days"]
    assert MONDAY.isoformat() not in other  # its own day is not an "other day"
    assert other["2026-12-08"] == ["08:00-18:00"]  # a free Tuesday: a 4 h shift may start 08:00-18:00
    assert len(other) == 6


def test_a_move_to_another_day_carries_its_date_and_a_bad_date_is_refused():
    [ok] = parse_proposals([{"type": "MOVE", "study_event_id": None, "work_shift_id": 2, "new_start": "12:00",
                             "new_date": "2026-12-08", "free_time_change_min": 0, "reason": "x"}], {1}, {2})
    assert ok.new_date == date(2026, 12, 8)
    [same_day] = parse_proposals([{"type": "MOVE", "study_event_id": None, "work_shift_id": 2, "new_start": "12:00",
                                   "free_time_change_min": 0, "reason": "x"}], {1}, {2})
    assert same_day.new_date is None
    with pytest.raises(ValueError):
        parse_proposals([{"type": "MOVE", "study_event_id": None, "work_shift_id": 2, "new_start": "12:00",
                          "new_date": "rytoj", "free_time_change_min": 0}], {1}, {2})
