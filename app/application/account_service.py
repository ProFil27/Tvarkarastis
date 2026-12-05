"""Deleting the user's account and all of their data (F-35, US-16).

Part of AK: the account and the data stored for it are removed in one database transaction (N-53). If the user
has a connected Google Calendar, it is disconnected first (KSK), so the access is cancelled and, if the user chose
so, the events the system created are removed; a calendar problem never prevents the deletion.
"""

import logging

from app.application.calendar_sync_service import CalendarSyncService
from app.application.errors import CalendarError
from app.application.ports import UserRepository
from app.domain.entities import CalendarAccountStatus

log = logging.getLogger(__name__)


class AccountService:
    def __init__(self, users: UserRepository, calendar: CalendarSyncService | None = None):
        self._users = users
        self._calendar = calendar

    def calendar_is_connected(self, user_id: int) -> bool:
        if self._calendar is None:
            return False
        return self._calendar.status(user_id).status != CalendarAccountStatus.NOT_CONNECTED

    def delete_account(self, user_id: int, remove_calendar_events: bool) -> str | None:
        """Delete the user and everything stored for them. Returns a CalendarError code if Google could not be
        reached while disconnecting (the account is deleted anyway), otherwise None.
        """
        warning = None
        if self.calendar_is_connected(user_id):
            try:
                warning = self._calendar.disconnect(user_id, remove_calendar_events).warning
            except CalendarError as exc:
                warning = exc.code
            except Exception:  # noqa: BLE001 - the user asked to delete everything: Google problems must not stop it
                log.exception("Disconnecting the calendar before deleting the account failed")
                warning = CalendarError.UNAVAILABLE
        self._users.delete(user_id)  # ON DELETE CASCADE: one transaction, all or nothing
        return warning
