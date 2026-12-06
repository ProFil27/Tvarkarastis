from datetime import date, datetime, timedelta

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from app.application.errors import RecommendationError, ValidationFailed
from app.application.week_view_service import monday_of
from app.domain.clock import local_today
from app.domain.rules import RECOMMENDATION_WEEKS
from app.web import messages
from app.web.context import current_user_id, login_required, services

recommendations_bp = Blueprint("recommendations", __name__, url_prefix="/recommendations")

_CONSENT = "recommendation_consent"  # the user agreed in this session to send a week's data to the AI provider (N-54)


def _parse_week(value: str | None) -> date:
    """Accept YYYY-MM-DD (N-07); an invalid or empty value falls back to the current week."""
    try:
        return monday_of(datetime.strptime(value or "", "%Y-%m-%d").date())
    except ValueError:
        return monday_of(local_today())


def _back(week: date):
    return redirect(url_for("recommendations.view", week=week.isoformat()))


def _groups(user_id: int, week_start: date) -> list[tuple[date, date, list]]:
    """The proposals of the selected week and of the weeks after it that a request covers, newest week last."""
    found = []
    for offset in range(RECOMMENDATION_WEEKS):
        week = week_start + timedelta(weeks=offset)
        items = services().recommendations.list_for_week(user_id, week)
        if items:
            found.append((week, week + timedelta(days=6), items))
    return found


@recommendations_bp.route("/", defaults={"week": None})
@recommendations_bp.route("/<week>")
@login_required
def view(week):
    user_id = current_user_id()
    week_start = _parse_week(week)
    compare = None
    compare_id = request.args.get("compare", type=int)
    if compare_id is not None:
        try:
            compare = services().recommendations.compare(user_id, compare_id)
        except RecommendationError as exc:
            flash(messages.recommendation_error(exc.code), "error")
    return render_template(
        "recommendations.html",
        week_start=week_start,
        week_end=date.fromordinal(week_start.toordinal() + 6),
        previous_week=date.fromordinal(week_start.toordinal() - 7),
        next_week=date.fromordinal(week_start.toordinal() + 7),
        groups=_groups(user_id, week_start),
        compare=compare,
        consent=session.get(_CONSENT, False),
    )


@recommendations_bp.route("/<week>/request", methods=["POST"])
@login_required
def request_recommendations(week):
    """Ask the AI agent for proposals for the week (F-38). The week's data leaves the system only with consent."""
    week_start = _parse_week(week)
    consent = request.form.get("consent") == "on"
    try:
        created = services().recommendations.request_recommendations(
            current_user_id(), week_start, consent, RECOMMENDATION_WEEKS
        )
    except RecommendationError as exc:
        flash(messages.recommendation_error(exc.code), "error")
    else:
        session[_CONSENT] = True
        weeks = len({r.week_start for r in created})
        flash(f"Gauta pasiūlymų: {len(created)} ({weeks} sav.).", "success")
    return _back(week_start)


@recommendations_bp.route("/<int:recommendation_id>/accept", methods=["POST"])
@login_required
def accept(recommendation_id):
    week_start = _parse_week(request.form.get("week"))
    try:
        services().recommendations.accept(current_user_id(), recommendation_id)
    except RecommendationError as exc:
        flash(messages.recommendation_error(exc.code), "error")
    else:
        flash("Rekomendacija priimta.", "success")
    return _back(week_start)


@recommendations_bp.route("/<int:recommendation_id>/reject", methods=["POST"])
@login_required
def reject(recommendation_id):
    """Reject a proposal with optional notes and get a new one (F-41)."""
    week_start = _parse_week(request.form.get("week"))
    try:
        created = services().recommendations.reject(
            current_user_id(), recommendation_id, request.form.get("notes", ""), session.get(_CONSENT, False)
        )
    except ValidationFailed as exc:
        flash(messages.translate(exc.errors)["notes"], "error")
    except RecommendationError as exc:
        if exc.code in (RecommendationError.NOT_FOUND, RecommendationError.NOT_PROPOSED):
            flash(messages.recommendation_error(exc.code), "error")
        else:  # the rejection itself was saved; only the new proposal could not be made
            flash("Rekomendacija atmesta. " + messages.recommendation_error(exc.code), "error")
    else:
        if created:
            flash(f"Rekomendacija atmesta. Gautas naujų pasiūlymų: {len(created)}.", "success")
        else:
            flash("Rekomendacija atmesta. Naują pasiūlymą gausite pažymėję sutikimą ir paprašę rekomendacijų.",
                  "success")
    return _back(week_start)
