"""Business limits defined by the specification."""

MIN_PASSWORD_LENGTH = 8  # F-01
MAX_PDF_SIZE_BYTES = 10 * 1024 * 1024  # N-03
MAX_SUBJECT_LENGTH = 100  # F-17
MAX_ROOM_LENGTH = 50  # F-17
MAX_WORKPLACE_LENGTH = 100  # F-18
MAX_SHIFT_REPEATS = 60  # most weekly shifts created by one "repeat until" request
LOCAL_TIMEZONE = "Europe/Vilnius"  # times shown to the user and sent to the calendar (N-29, N-26)
SYNC_RETRY_DELAYS = (1, 2, 4)  # seconds to wait before each retry of a calendar request (N-31)
REMINDER_WINDOW_DAYS = 7  # F-20
SEMESTER_LENGTH_DAYS = 120  # TODO: replace with the real semester calendar

# Sprint 3: free time blocks and recommendations (N-50, F-36, F-41)
DEFAULT_DAY_START = "08:00"  # DAY_START: free time is searched from this time ...
DEFAULT_DAY_END = "22:00"  # DAY_END: ... until this time
DEFAULT_FREE_TIME_MIN_MINUTES = 60  # FREE_TIME_MIN_MINUTES: shorter gaps are not free time blocks
MAX_RECOMMENDATION_NOTES_LENGTH = 500  # F-41: the user's notes when a recommendation is rejected
MAX_SUBGROUP = 9  # the "Pogrupis" column holds 0 (the whole stream) or a subgroup number
MAX_SHIFT_MOVE_MINUTES = 120  # a work shift may only be moved slightly: at most this far from its current start
MAX_RECOMMENDATIONS_PER_REQUEST = 3  # at most this many proposals are kept from one AI answer
RECOMMENDATION_WEEKS = 4  # one request covers the selected week and the weeks after it, this many weeks in all
