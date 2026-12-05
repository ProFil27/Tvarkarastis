"""Deleting the account and all data (F-35, N-53, N-54, US-16)."""

import re
from pathlib import Path

from app.application.account_service import AccountService
from app.application.auth_service import AuthService
from app.application.errors import CalendarError
from app.container import Services
from app.web import create_app
from tests import fakes
from tests.test_calendar_export import World as CalendarWorld


def make(connected=True, exported=True):
    calendar = CalendarWorld(connected=connected).with_data()
    if exported and connected:
        calendar.service.export(1)
    users = fakes.FakeUserRepository()
    users.add("Jonas", "j@x.lt", "hashed:Slaptazodis123", False)  # user 1
    accounts = AccountService(users, calendar.service)
    return accounts, users, calendar


def test_the_account_is_deleted_and_a_connected_calendar_is_disconnected_first():
    accounts, users, calendar = make()

    warning = accounts.delete_account(1, remove_calendar_events=True)

    assert warning is None and users.deleted == [1] and users.users == {}
    assert calendar.provider.events == {} and calendar.links.list_links(1) == []  # the events we created are gone
    assert calendar.provider.calls_named("revoke")  # Google's access is cancelled


def test_by_default_the_calendar_events_stay():
    accounts, users, calendar = make()
    accounts.delete_account(1, remove_calendar_events=False)
    assert users.deleted == [1] and len(calendar.provider.events) == 4


def test_a_google_problem_never_stops_the_deletion():
    accounts, users, calendar = make()
    calendar.provider.errors = {"delete_event": CalendarError(CalendarError.UNAVAILABLE),
                                "revoke": CalendarError(CalendarError.UNAVAILABLE)}

    warning = accounts.delete_account(1, remove_calendar_events=True)

    assert warning == CalendarError.UNAVAILABLE and users.deleted == [1]  # N-53


def test_an_unexpected_calendar_failure_does_not_stop_the_deletion_either():
    accounts, users, calendar = make()

    def broken(user_id, remove_events):
        raise RuntimeError("boom")

    calendar.service.disconnect = broken
    assert accounts.delete_account(1, remove_calendar_events=True) == CalendarError.UNAVAILABLE
    assert users.deleted == [1]


def test_without_a_calendar_there_is_only_the_deletion():
    accounts, users, calendar = make(connected=False)
    assert accounts.delete_account(1, remove_calendar_events=True) is None
    assert users.deleted == [1] and calendar.provider.calls == []
    assert AccountService(users).calendar_is_connected(1) is False


def test_the_database_removes_everything_that_belongs_to_the_user_in_one_statement():
    """Every table that refers to a user is declared ON DELETE CASCADE, so DELETE FROM users removes all data (N-53)."""
    schema = (Path(__file__).parent.parent / "db" / "schema.sql").read_text(encoding="utf-8")
    references = re.findall(r"^\s*(\w+)\s+INTEGER[^,\n]*REFERENCES users\(id\)([^,\n]*)", schema, re.MULTILINE)

    assert len(references) >= 11  # pdf_documents ... recommendations, sync_operations
    assert all("ON DELETE CASCADE" in rest for _, rest in references)
    for table in ("pdf_documents", "schedules", "workplaces", "ai_requests", "conflicts", "notifications",
                  "recommendations", "calendar_accounts", "calendar_events", "sync_operations", "reminder_settings"):
        body = re.search(rf"CREATE TABLE {table} \((.*?)\n\);", schema, re.S).group(1)
        assert "REFERENCES users(id) ON DELETE CASCADE" in body, table
    # what hangs off schedules / workplaces goes with them
    for table, parent in (("subjects", "schedules"), ("study_events", "schedules"), ("work_shifts", "workplaces")):
        body = re.search(rf"CREATE TABLE {table} \((.*?)\n\);", schema, re.S).group(1)
        assert f"REFERENCES {parent}(id) ON DELETE CASCADE" in body, table


# ----------------------------------------------------------------------------- the window

def make_client(connected=True):
    accounts, users, calendar = make(connected=connected)
    auth = AuthService(users, fakes.FakeHasher())
    client = create_app(services=Services(auth=auth, accounts=accounts, calendar=calendar.service)).test_client()
    with client.session_transaction() as session:
        session["user_id"] = 1
        session["user_name"] = "Jonas"
    return client, users, calendar


def test_the_window_requires_login():
    assert create_app(services=Services()).test_client().get("/account/delete").status_code == 302


def test_the_confirmation_lists_what_is_deleted_and_changes_nothing():
    client, users, calendar = make_client()

    page = client.get("/account/delete").get_data(as_text=True)

    assert "Ištrinti paskyrą?" in page and "Atšaukti" in page
    for word in ("tvarkaraščiai", "studijų įvykiai", "darbo pamainos", "konfliktai", "pranešimai", "PDF dokumentai",
                 "rekomendacijos", "Tęsti?"):
        assert word in page
    assert "Palikti Google Calendar įvykius" in page and "Pašalinti sistemos sukurtus Google Calendar įvykius" in page
    assert users.users and len(calendar.provider.events) == 4  # nothing was deleted by opening the window


def test_the_calendar_choice_is_offered_only_when_a_calendar_is_connected():
    client, _, _ = make_client(connected=False)
    assert "Google Calendar įvykius" not in client.get("/account/delete").get_data(as_text=True)


def test_every_page_has_the_delete_account_button():
    client, _, _ = make_client()
    assert "Ištrinti paskyrą" in client.get("/calendar/").get_data(as_text=True)


def test_confirming_deletes_the_data_ends_the_session_and_shows_the_login_window():
    client, users, calendar = make_client()

    response = client.post("/account/delete", data={"calendar": "remove"}, follow_redirects=True)

    page = response.get_data(as_text=True)
    assert "Paskyra ir visi duomenys ištrinti." in page and "Prisijungti" in page
    assert users.users == {} and calendar.provider.events == {}
    with client.session_transaction() as session:
        assert "user_id" not in session
    assert client.get("/week/").status_code == 302  # signed out: the data is no longer reachable


def test_a_calendar_warning_is_shown_after_the_deletion():
    client, users, calendar = make_client()
    calendar.provider.errors = {"revoke": CalendarError(CalendarError.UNAVAILABLE)}
    page = client.post("/account/delete", data={"calendar": "keep"}, follow_redirects=True).get_data(as_text=True)
    assert "Paskyra ir visi duomenys ištrinti." in page and "Kalendoriaus tiekėjas nepasiekiamas" in page
    assert users.users == {}


def test_cancelling_leaves_everything_as_it_was():
    client, users, _ = make_client()
    link = re.search(r'href="([^"]+)">Atšaukti', client.get("/account/delete").get_data(as_text=True)).group(1)
    assert client.get(link).status_code == 302  # back to the start page; no deletion request was sent
    assert users.users
