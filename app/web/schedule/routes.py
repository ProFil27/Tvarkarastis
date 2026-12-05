from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from app.application.errors import (
    RecognitionFailed,
    ReplaceConfirmationRequired,
    RowsValidationFailed,
    ValidationFailed,
)
from app.application.schedule_import_service import ReviewRow
from app.domain.entities import StudyEventType, WeekPattern
from app.domain.weekday import Weekday
from app.web import messages
from app.web.context import current_user_id, login_required, services

schedule_bp = Blueprint("schedule", __name__, url_prefix="/schedule")

_PENDING_ROWS = "pending_review_rows"
_PENDING_PDF_ID = "pending_pdf_document_id"
_PENDING_PERIOD = "pending_period"

_EVENT_TYPE_CHOICES = [
    (StudyEventType.LECTURE.value, "Paskaita"),
    (StudyEventType.PRACTICAL.value, "Pratybos"),
    (StudyEventType.LABORATORY.value, "Laboratoriniai darbai"),
]
_WEEKDAY_CHOICES = [(weekday.value, weekday.label) for weekday in Weekday]
_WEEK_PATTERN_CHOICES = [
    (WeekPattern.EVERY_WEEK.value, "Kiekvieną savaitę"),
    (WeekPattern.WEEK_1.value, "1 savaitė"),
    (WeekPattern.WEEK_2.value, "2 savaitė"),
]


def _render_review(rows: list[dict], errors: list[dict], period: dict, period_errors: dict | None = None):
    return render_template(
        "review.html",
        entries=rows,
        errors=errors,
        period=period,
        period_errors=period_errors or {},
        weekday_choices=_WEEKDAY_CHOICES,
        event_type_choices=_EVENT_TYPE_CHOICES,
        week_pattern_choices=_WEEK_PATTERN_CHOICES,
    )


def _clear_pending() -> None:
    session.pop(_PENDING_ROWS, None)
    session.pop(_PENDING_PDF_ID, None)
    session.pop(_PENDING_PERIOD, None)


@schedule_bp.route("/upload", methods=["GET", "POST"])
@login_required
def upload():
    if request.method == "GET":
        return render_template("upload.html", error=None)

    pdf_file = request.files.get("pdf_file")
    if pdf_file is None or pdf_file.filename == "":
        return render_template("upload.html", error=messages.translate({"file": "no_file"})["file"])

    try:
        result = services().schedule_import.upload_and_recognize(
            current_user_id(),
            pdf_file.filename,
            pdf_file.read(),
            request.form.get("ai_consent") == "on",
            request.form.get("replace_existing") == "on",
        )
    except ValidationFailed as exc:
        return render_template("upload.html", error=messages.translate(exc.errors)["file"])
    except RecognitionFailed:
        return render_template("upload.html", error=messages.RECOGNITION_FAILED)

    session[_PENDING_ROWS] = [row.to_dict() for row in result.rows]
    session[_PENDING_PDF_ID] = result.pdf_document_id
    session[_PENDING_PERIOD] = {"valid_from": result.valid_from, "valid_to": result.valid_to}
    return redirect(url_for("schedule.review"))


@schedule_bp.route("/review", methods=["GET"])
@login_required
def review():
    rows = session.get(_PENDING_ROWS)
    if not rows:
        flash("Nėra atpažintų duomenų peržiūrai. Pirmiausia įkelkite tvarkaraštį.", "error")
        return redirect(url_for("schedule.upload"))
    return _render_review(rows, [{} for _ in rows], session.get(_PENDING_PERIOD, {}))


def _rows_from_form() -> list[ReviewRow]:
    return [
        ReviewRow(
            subject=request.form.get(f"subject_{i}", ""),
            event_type=request.form.get(f"event_type_{i}", ""),
            day_of_week=request.form.get(f"day_of_week_{i}", ""),
            start_time=request.form.get(f"start_time_{i}", ""),
            end_time=request.form.get(f"end_time_{i}", ""),
            room=request.form.get(f"room_{i}", ""),
            is_mandatory=request.form.get(f"is_mandatory_{i}") == "on",
            week_pattern=request.form.get(f"week_pattern_{i}", WeekPattern.EVERY_WEEK.value),
            subgroup=request.form.get(f"subgroup_{i}", "0"),
            is_active=request.form.get(f"is_active_{i}") == "on",
        )
        for i in range(int(request.form.get("row_count", 0)))
    ]


@schedule_bp.route("/review", methods=["POST"])
@login_required
def submit_review():
    pdf_document_id = session.get(_PENDING_PDF_ID)
    if pdf_document_id is None:
        flash("Sesija baigėsi, įkelkite tvarkaraštį iš naujo.", "error")
        return redirect(url_for("schedule.upload"))

    if request.form.get("action") == "reject":
        services().schedule_import.reject(pdf_document_id)
        _clear_pending()
        flash("Atpažinti duomenys atmesti.", "success")
        return redirect(url_for("schedule.upload"))

    rows = _rows_from_form()
    period = {
        "valid_from": request.form.get("valid_from", "").strip(),
        "valid_to": request.form.get("valid_to", "").strip(),
    }

    if request.form.get("action") == "cancel_replace":
        # Keep the reviewed rows, leave the old schedule untouched.
        session[_PENDING_ROWS] = [row.to_dict() for row in rows]
        session[_PENDING_PERIOD] = period
        flash("Senasis tvarkaraštis nepakeistas.", "success")
        return redirect(url_for("schedule.review"))

    try:
        services().schedule_import.confirm(
            current_user_id(),
            pdf_document_id,
            rows,
            **period,
            replace_confirmed=request.form.get("action") == "confirm_replace",
        )
    except ReplaceConfirmationRequired as exc:
        return render_template(
            "replace_confirm.html", rows=[row.to_dict() for row in rows], period=period, count=exc.event_count
        )
    except RowsValidationFailed as exc:
        return _render_review([row.to_dict() for row in rows], [messages.translate(e) for e in exc.errors], period)
    except ValidationFailed as exc:
        return _render_review(
            [row.to_dict() for row in rows], [{} for _ in rows], period, messages.translate(exc.errors)
        )

    _clear_pending()
    flash("Tvarkaraštis išsaugotas.", "success")
    return redirect(url_for("home.index"))
