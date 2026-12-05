"""Lithuanian user-facing messages for the error codes produced by services."""

from app.application.calendar_texts import calendar_error_text
from app.domain.rules import (
    MAX_PDF_SIZE_BYTES,
    MAX_RECOMMENDATION_NOTES_LENGTH,
    MAX_ROOM_LENGTH,
    MAX_SHIFT_REPEATS,
    MAX_SUBJECT_LENGTH,
    MAX_WORKPLACE_LENGTH,
    MIN_PASSWORD_LENGTH,
)

_MESSAGES = {
    ("name", "required"): "Vardas yra privalomas.",
    ("email", "required"): "El. paštas yra privalomas.",
    ("email", "invalid_format"): "Neteisingas el. pašto formatas.",
    ("email", "already_registered"): "Šis el. paštas jau užregistruotas.",
    ("password", "required"): "Slaptažodis yra privalomas.",
    ("password", "too_short"): f"Slaptažodis turi būti ne trumpesnis nei {MIN_PASSWORD_LENGTH} simboliai.",
    ("workplace_name", "required"): "Darbovietė yra privaloma.",
    ("workplace_name", "too_long"): (
        f"Darbovietės pavadinimas negali būti ilgesnis nei {MAX_WORKPLACE_LENGTH} simbolių."
    ),
    ("work_date", "invalid_date"): "Data turi būti formatu MMMM-mm-dd.",
    ("repeat_until", "invalid_date"): "Data turi būti formatu MMMM-mm-dd.",
    ("repeat_until", "before_start"): "Kartojimo pabaiga negali būti ankstesnė už pirmą datą.",
    ("repeat_until", "too_many"): f"Vienu metu galima sukurti ne daugiau kaip {MAX_SHIFT_REPEATS} pamainų.",
    ("weekday", "invalid_choice"): "Pasirinkite savaitės dieną.",
    ("day_of_week", "invalid_choice"): "Pasirinkite savaitės dieną.",
    ("subject", "required"): "Dalykas yra privalomas.",
    ("subject", "too_long"): f"Dalyko pavadinimas negali būti ilgesnis nei {MAX_SUBJECT_LENGTH} simbolių.",
    ("room", "too_long"): f"Auditorija negali būti ilgesnė nei {MAX_ROOM_LENGTH} simbolių.",
    ("event_type", "invalid_choice"): "Pasirinkite įvykio tipą.",
    ("week_pattern", "invalid_choice"): "Pasirinkite savaitę.",
    ("subgroup", "invalid_choice"): "Pogrupis – skaičius nuo 0 iki 9.",
    ("valid_from", "invalid_date"): "Data turi būti formatu MMMM-mm-dd.",
    ("valid_to", "invalid_date"): "Data turi būti formatu MMMM-mm-dd.",
    ("valid_to", "end_not_after_start"): "Pabaigos data turi būti vėlesnė už pradžios datą.",
    ("start_time", "invalid_time"): "Pradžios laikas turi būti formatu VV:MM.",
    ("end_time", "invalid_time"): "Pabaigos laikas turi būti formatu VV:MM.",
    ("end_time", "end_not_after_start"): "Pabaigos laikas turi būti vėlesnis už pradžios laiką.",
    ("notes", "too_long"): f"Pastabos negali būti ilgesnės nei {MAX_RECOMMENDATION_NOTES_LENGTH} simbolių.",
    ("file", "no_file"): "Pasirinkite PDF failą.",
    ("file", "not_pdf"): "Galima įkelti tik PDF formato failą.",
    ("file", "too_large"): f"Failo dydis negali viršyti {MAX_PDF_SIZE_BYTES // (1024 * 1024)} MB.",
    ("file", "consent_required"): "Prieš įkeldami failą patvirtinkite sutikimą siųsti jį DI paslaugos tiekėjui.",
}

LOGIN_FAILED = "Neteisingas el. paštas arba slaptažodis."
RECOGNITION_FAILED = "Nepavyko atpažinti tvarkaraščio. Bandykite įkelti failą iš naujo."


RECOMMENDATION_ERRORS = {
    "CONSENT_REQUIRED": "Prieš siųsdami savaitės duomenis DI paslaugai patvirtinkite sutikimą.",
    "NOT_FOUND": "Rekomendacija nerasta.",
    "NOT_PROPOSED": "Ši rekomendacija jau priimta arba atmesta.",
    "OUTDATED": "Tvarkaraštis pasikeitė ir rekomendacija nebetinka. Paprašykite naujų rekomendacijų.",
    "FAILED": "Rekomendacijų nepavyko gauti. Bandykite dar kartą.",
    "NOTHING_TO_SUGGEST": "Šiai savaitei naujų rekomendacijų nėra.",
}

OPERATION_LABELS = {"EXPORT": "Eksportas", "UPDATE": "Atnaujinimas"}


def calendar_error(code: str) -> str:
    """Lithuanian text (cause and next step) for a CalendarError code (F-25, F-31)."""
    return calendar_error_text(code)


def recommendation_error(code: str) -> str:
    """Lithuanian text (cause and next step) for a RecommendationError code (F-38, F-39, N-52)."""
    return RECOMMENDATION_ERRORS.get(code, RECOMMENDATION_ERRORS["FAILED"])


def translate(errors: dict[str, str]) -> dict[str, str]:
    """Map {field: code} to {field: Lithuanian message}."""
    return {field: _MESSAGES.get((field, code), code) for field, code in errors.items()}
