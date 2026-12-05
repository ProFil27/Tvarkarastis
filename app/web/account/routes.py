from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from app.web import messages
from app.web.context import current_user_id, login_required, services

account_bp = Blueprint("account", __name__, url_prefix="/account")


@account_bp.route("/delete", methods=["GET"])
@login_required
def confirm_delete():
    """The confirmation window; nothing is deleted until the user confirms (F-35)."""
    return render_template(
        "account_delete.html", calendar_connected=services().accounts.calendar_is_connected(current_user_id())
    )


@account_bp.route("/delete", methods=["POST"])
@login_required
def delete():
    """Delete the account and every piece of data stored for it, then end the session (F-35)."""
    warning = services().accounts.delete_account(current_user_id(), request.form.get("calendar") == "remove")
    session.clear()
    flash("Paskyra ir visi duomenys ištrinti.", "success")
    if warning:
        flash(messages.calendar_error(warning) + " Prieiga lokaliai pašalinta.", "error")
    return redirect(url_for("auth.login"))
