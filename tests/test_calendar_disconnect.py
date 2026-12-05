"""Disconnecting Google Calendar (F-34, N-53, US-15): tokens, links and, if the user wants, the events we created."""

from datetime import datetime

import pytest

from app.application.errors import CalendarError
from app.container import Services
from app.domain.entities import CalendarAccountStatus
from app.web import create_app
from tests.test_calendar_export import World


def exported_world(provider=None):
    world = World(provider).with_data()
    world.provider.events["someone-elses-birthday"] = {"summary": "Gimtadienis"}  # not created by the system
    world.service.export(1)
    return world


def test_keeping_the_events_removes_the_tokens_and_links_but_leaves_the_calendar_alone():
    world = exported_world()

    result = world.service.disconnect(1, remove_events=False)

    assert (result.removed_events, result.failed_events, result.warning) == (0, 0, None)
    account = world.accounts.get(1)
    assert account.status == CalendarAccountStatus.NOT_CONNECTED
    assert account.access_token_enc is None and account.refresh_token_enc is None and account.google_email is None
    assert world.links.list_links(1) == []  # N-21: only this user's links are gone ...
    assert len(world.provider.events) == 5 and world.provider.calls_named("delete_event") == []  # ... nothing in Google
    assert world.provider.calls_named("revoke") == [("revoke", "refresh-1")]  # Google's access is cancelled
    assert world.service.status(1).status == CalendarAccountStatus.NOT_CONNECTED


def test_removing_the_events_deletes_only_the_ones_the_system_created():
    world = exported_world()
    world.links.unlink_study_event(world.schedules.list_study_events(1)[0].id)  # an orphan link is ours as well

    result = world.service.disconnect(1, remove_events=True)

    assert (result.removed_events, result.failed_events) == (4, 0) and result.warning is None
    assert world.provider.events == {"someone-elses-birthday": {"summary": "Gimtadienis"}}  # F-34, N-53
    assert world.links.list_links(1) == [] and world.accounts.get(1).access_token_enc is None


def test_another_users_links_are_not_touched():
    world = exported_world()
    world.links.add_link(2, None, None, "other-user-event", datetime.now())

    world.service.disconnect(1, remove_events=True)

    assert [link.google_event_id for link in world.links.list_links(2)] == ["other-user-event"]


def test_the_tokens_are_removed_even_when_google_cannot_be_reached():
    world = exported_world(provider=None)
    world.provider.errors = {"delete_event": CalendarError(CalendarError.UNAVAILABLE),
                             "revoke": CalendarError(CalendarError.UNAVAILABLE)}

    result = world.service.disconnect(1, remove_events=True)

    assert result.warning == CalendarError.UNAVAILABLE and result.failed_events == 4 and result.removed_events == 0
    assert world.accounts.get(1).status == CalendarAccountStatus.NOT_CONNECTED
    assert world.accounts.get(1).access_token_enc is None and world.links.list_links(1) == []  # N-53


def test_a_revoke_error_is_only_a_warning():
    world = exported_world()
    world.provider.errors = {"revoke": CalendarError(CalendarError.UNAVAILABLE)}

    result = world.service.disconnect(1, remove_events=False)

    assert result.warning == CalendarError.UNAVAILABLE
    assert world.accounts.get(1).status == CalendarAccountStatus.NOT_CONNECTED


def test_tokens_that_no_longer_work_do_not_prevent_the_disconnect():
    world = exported_world()
    world.accounts.accounts[1] = world.accounts.get(1).__class__(
        1, CalendarAccountStatus.CONNECTED, "student@gmail.com", "broken-not-encrypted", "broken", None)
    calls_before = len(world.provider.calls)

    result = world.service.disconnect(1, remove_events=True)

    assert result.warning == CalendarError.AUTH_EXPIRED and world.accounts.get(1).access_token_enc is None
    assert len(world.provider.calls) == calls_before  # nothing could be sent to Google
    assert world.links.list_links(1) == []


def test_a_reconnect_required_account_can_be_disconnected_too():
    world = exported_world()
    world.accounts.set_status(1, CalendarAccountStatus.RECONNECT_REQUIRED)
    world.service.disconnect(1, remove_events=False)
    assert world.accounts.get(1).status == CalendarAccountStatus.NOT_CONNECTED


def test_there_is_nothing_to_disconnect_without_a_connected_account():
    for world in (World(connected=False), World(connected=False)):
        with pytest.raises(CalendarError) as exc:
            world.service.disconnect(1, remove_events=True)
        assert exc.value.code == CalendarError.NOT_CONNECTED and world.provider.calls == []
    world = World()
    world.service.disconnect(1, remove_events=False)
    with pytest.raises(CalendarError):  # a second time
        world.service.disconnect(1, remove_events=False)


def test_after_disconnecting_changes_are_no_longer_sent_to_google_and_exporting_needs_a_new_connection():
    world = exported_world()
    world.service.disconnect(1, remove_events=False)
    calls = len(world.provider.calls)

    world.service.on_data_changed(1)
    with pytest.raises(CalendarError) as exc:
        world.service.export(1)

    assert len(world.provider.calls) == calls and exc.value.code == CalendarError.NOT_CONNECTED


def test_the_number_of_events_the_system_created_is_known_for_the_confirmation_window():
    world = exported_world()
    assert world.service.linked_event_count(1) == 4 and world.service.linked_event_count(2) == 0


# ----------------------------------------------------------------------------- the window

def make_client(world):
    client = create_app(services=Services(calendar=world.service)).test_client()
    with client.session_transaction() as session:
        session["user_id"] = 1
    return client


def test_the_calendar_window_offers_the_disconnect_and_asks_for_confirmation_first():
    world = exported_world()
    client = make_client(world)

    page = client.get("/calendar/").get_data(as_text=True)
    assert "Atjungti Google Calendar" in page and "Palikti kalendoriaus įvykius" not in page  # not yet

    confirm = client.get("/calendar/?confirm=disconnect").get_data(as_text=True)
    assert "Atjungti Google Calendar?" in confirm and "Palikti kalendoriaus įvykius" in confirm
    assert "Pašalinti sistemos sukurtus įvykius (4)" in confirm and "Atšaukti" in confirm
    assert world.accounts.get(1).status == CalendarAccountStatus.CONNECTED  # nothing happened yet


def test_confirming_shows_the_result_and_the_not_connected_state():
    world = exported_world()
    client = make_client(world)

    page = client.post("/calendar/disconnect", data={"events": "remove"}, follow_redirects=True).get_data(as_text=True)

    assert "Google Calendar atjungtas." in page and "Pašalinta įvykių: 4." in page
    assert "Neprijungta" in page and "Prijungti Google Calendar" in page and "Atjungti Google Calendar" not in page
    assert len(world.provider.events) == 1


def test_the_default_choice_keeps_the_events():
    world = exported_world()
    client = make_client(world)
    client.post("/calendar/disconnect", data={}, follow_redirects=True)
    assert len(world.provider.events) == 5


def test_a_google_problem_is_shown_as_a_warning_after_the_tokens_were_removed():
    world = exported_world()
    world.provider.errors = {"revoke": CalendarError(CalendarError.UNAVAILABLE)}
    page = make_client(world).post("/calendar/disconnect", data={"events": "keep"},
                                   follow_redirects=True).get_data(as_text=True)
    assert "Google Calendar atjungtas." in page and "Kalendoriaus tiekėjas nepasiekiamas" in page
    assert "Prieigos žetonai lokaliai pašalinti" in page


def test_the_confirmation_is_not_shown_when_nothing_is_connected():
    client = make_client(World(connected=False))
    page = client.get("/calendar/?confirm=disconnect").get_data(as_text=True)
    assert "Atjungti Google Calendar?" not in page and "Atjungti Google Calendar" not in page
