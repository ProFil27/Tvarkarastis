"""Free time blocks and their display in the week view (F-36, F-37, N-50, US-17)."""

from datetime import date, time

import pytest

from app.application.week_view_service import WeekViewService
from app.container import Services
from app.domain.free_time import FreeTimeConfig, free_blocks
from app.infrastructure.config import Settings
from app.web import create_app
from tests import fakes
from tests.fakes import MONDAY, sample_event

DAY = date(2026, 11, 16)


def spans(blocks):
    return [(b.start.strftime("%H:%M"), b.end.strftime("%H:%M"), b.duration_minutes) for b in blocks]


def test_an_empty_day_is_one_block_from_day_start_to_day_end():
    assert spans(free_blocks(DAY, [])) == [("08:00", "22:00", 840)]


def test_gaps_between_busy_intervals_are_blocks_and_the_busy_time_is_not():
    busy = [(time(10, 15), time(11, 45))]
    assert spans(free_blocks(DAY, busy)) == [("08:00", "10:15", 135), ("11:45", "22:00", 615)]


def test_overlapping_and_touching_intervals_count_as_one_busy_interval():
    busy = [(time(9, 0), time(13, 0)), (time(8, 30), time(10, 0)), (time(13, 0), time(14, 0))]
    assert spans(free_blocks(DAY, busy)) == [("14:00", "22:00", 480)]  # N-50


def test_gaps_shorter_than_the_minimum_are_not_free_time_blocks():
    busy = [(time(8, 0), time(9, 0)), (time(9, 59), time(21, 0))]  # a 59 minute gap and a 60 minute one at the end
    assert spans(free_blocks(DAY, busy)) == [("21:00", "22:00", 60)]
    assert free_blocks(DAY, [(time(8, 0), time(21, 30))]) == []  # only 30 minutes are left


def test_intervals_outside_the_day_are_clipped_or_ignored():
    busy = [(time(6, 0), time(9, 0)), (time(21, 0), time(23, 30)), (time(22, 0), time(23, 0))]
    assert spans(free_blocks(DAY, busy)) == [("09:00", "21:00", 720)]


def test_the_day_window_and_the_minimum_come_from_the_configuration():
    config = FreeTimeConfig(time(9, 0), time(18, 0), 120)
    assert spans(free_blocks(DAY, [(time(10, 0), time(16, 30))], config)) == []  # 60 and 90 minute gaps
    assert spans(free_blocks(DAY, [(time(12, 0), time(13, 0))], config)) == [
        ("09:00", "12:00", 180), ("13:00", "18:00", 300)]


def test_invalid_configuration_is_rejected():
    with pytest.raises(RuntimeError):
        FreeTimeConfig.from_text("22:00", "08:00", 60)
    with pytest.raises(RuntimeError):
        FreeTimeConfig.from_text("8", "22:00", 60)
    with pytest.raises(RuntimeError):
        FreeTimeConfig.from_text("08:00", "22:00", 0)
    assert FreeTimeConfig.from_text("07:30", "23:00", "45") == FreeTimeConfig(time(7, 30), time(23, 0), 45)


def test_settings_read_the_free_time_parameters(tmp_path, monkeypatch):
    path = tmp_path / "config.ini"
    path.write_text(
        "[database]\nname=x\nuser=x\npassword=x\n[app]\nsecret_key=x\n[free_time]\nday_start=07:00\nmin_minutes=90\n",
        encoding="utf-8",
    )
    for name in ("DAY_START", "DAY_END", "FREE_TIME_MIN_MINUTES", "DB_NAME", "DB_USER", "DB_PASSWORD", "SECRET_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("app.infrastructure.config._load_dotenv", lambda path: None)

    settings = Settings(str(path))

    assert settings.free_time == FreeTimeConfig(time(7, 0), time(22, 0), 90)  # DAY_END uses the default


# ----------------------------------------------------------------------------- the week view

def make_week_view(config=None):
    schedules, shifts = fakes.FakeScheduleRepository(), fakes.FakeWorkShiftRepository()
    conflicts, notifications = fakes.FakeConflictRepository(), fakes.FakeNotificationRepository()
    service = WeekViewService(schedules, shifts, conflicts, notifications, *([config] if config else []))
    return service, schedules, shifts


def test_the_week_view_lists_the_free_blocks_of_every_day_and_counts_them():
    service, schedules, shifts = make_week_view()
    schedules.add(1, None, date(2026, 9, 1), date(2026, 12, 20), [sample_event(start=time(10, 15), end=time(11, 45))])
    shifts.add(1, "Kavinė", MONDAY, time(14, 0), time(18, 0))

    week = service.get_week(1, MONDAY)

    monday = week.days[0]
    assert spans(monday.free_blocks) == [("08:00", "10:15", 135), ("11:45", "14:00", 135), ("18:00", "22:00", 240)]
    assert [len(day.free_blocks) for day in week.days] == [3, 1, 1, 1, 1, 1, 1]
    assert week.free_block_count == 9


def test_a_week_without_blocks_shows_zero():
    service, schedules, shifts = make_week_view()
    schedules.add(1, None, date(2026, 9, 1), date(2026, 12, 20), [sample_event(start=time(8, 0), end=time(22, 0))])
    week = service.get_week(1, MONDAY)
    assert week.days[0].free_blocks == [] and week.free_block_count == 6  # the other six days are free


def test_the_week_page_shows_the_blocks_with_text_and_the_count():
    service, schedules, shifts = make_week_view()
    schedules.add(1, None, date(2026, 9, 1), date(2026, 12, 20), [sample_event(start=time(10, 15), end=time(11, 45))])
    client = create_app(services=Services(week_view=service)).test_client()
    with client.session_transaction() as session:
        session["user_id"] = 1

    page = client.get("/week/2026-10-26").get_data(as_text=True)

    assert "Laisvo laiko blokų: 8" in page
    assert "08:00–10:15 · Laisva (135 min.)" in page and "11:45–22:00 · Laisva (615 min.)" in page
    assert "Laisvas laikas" in page  # the new column
