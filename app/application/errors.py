"""Application-level errors.

Validation errors carry machine-readable codes (e.g. "required", "too_short");
the web layer translates them into Lithuanian messages.
"""


class ValidationFailed(Exception):
    """One or more fields are invalid. `errors` maps field name -> error code."""

    def __init__(self, errors: dict[str, str]):
        super().__init__(f"Validation failed: {errors}")
        self.errors = errors


class RowsValidationFailed(Exception):
    """Reviewed schedule rows are invalid. `errors` has one dict (field -> code) per row."""

    def __init__(self, errors: list[dict[str, str]]):
        super().__init__("Schedule rows are invalid")
        self.errors = errors


class RecognitionFailed(Exception):
    """The recognizer could not read the timetable (F-05)."""

    def __init__(self, message: str, attempts: int):
        super().__init__(message)
        self.attempts = attempts


class AnalysisFailed(Exception):
    """The conflict analyzer did not return a valid result."""

    def __init__(self, message: str, attempts: int):
        super().__init__(message)
        self.attempts = attempts


class ReplaceConfirmationRequired(Exception):
    """The new schedule replaces the old one; nothing is changed until the user confirms (F-23)."""

    def __init__(self, event_count: int):
        super().__init__(f"{event_count} existing study events would be removed")
        self.event_count = event_count


class CalendarError(Exception):
    """A calendar operation failed. `code` is one of the constants below; the web layer translates it."""

    NOT_CONFIGURED = "NOT_CONFIGURED"  # Google settings are missing
    CONSENT_REQUIRED = "CONSENT_REQUIRED"  # the user did not agree to send data to Google
    NOT_CONNECTED = "NOT_CONNECTED"
    NOT_EXPORTED = "NOT_EXPORTED"  # nothing was exported yet, so there is nothing to update
    ACCESS_DENIED = "ACCESS_DENIED"  # the user refused access on Google's page
    INVALID_STATE = "INVALID_STATE"  # the OAuth state did not match (CSRF protection)
    INVALID_CODE = "INVALID_CODE"  # Google rejected the authorization code
    UNAVAILABLE = "UNAVAILABLE"  # network error, HTTP 5xx or 429 after the retries
    AUTH_EXPIRED = "AUTH_EXPIRED"  # tokens are no longer valid: the user must connect again
    NOT_FOUND = "NOT_FOUND"  # the Google event no longer exists
    REJECTED = "REJECTED"  # Google refused the request (HTTP 4xx)

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


class RecommendationFailed(Exception):
    """The recommendation agent did not return a valid answer (N-52)."""

    def __init__(self, message: str, attempts: int):
        super().__init__(message)
        self.attempts = attempts


class RecommendationError(Exception):
    """A recommendation operation cannot be done. `code` is one of the constants below; the web layer translates it."""

    CONSENT_REQUIRED = "CONSENT_REQUIRED"  # the user did not agree to send the week's data to the AI provider (N-54)
    NOT_FOUND = "NOT_FOUND"  # no such recommendation, or it belongs to another user (N-21)
    NOT_PROPOSED = "NOT_PROPOSED"  # it was already accepted or rejected
    OUTDATED = "OUTDATED"  # the lecture or shift it refers to has been changed or removed since
    FAILED = "FAILED"  # the AI request failed after 3 attempts (N-52)
    NOTHING_TO_SUGGEST = "NOTHING_TO_SUGGEST"  # the agent found no useful change for this week

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code
