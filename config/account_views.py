"""Flask forms for the single-user FPL connection."""

import os
import secrets
from pathlib import Path

from flask import (
    Blueprint,
    Flask,
    Response,
    abort,
    current_app,
    flash,
    redirect,
    request,
    session,
    url_for,
)

from config.fpl_account import AccountError, FPLAccount, valid_redirect_uri

account_routes = Blueprint("fpl_account", __name__, url_prefix="/account")


def init_account(app: Flask, secret: str) -> None:
    """Enable the account card only with complete operator configuration."""
    client_id = os.getenv("FPL_OIDC_CLIENT_ID", "").strip()
    redirect_uri = os.getenv("FPL_OIDC_REDIRECT_URI", "").strip()
    if client_id and valid_redirect_uri(redirect_uri) and len(secret) >= 32:
        app.extensions["fpl_account"] = FPLAccount(
            client_id, redirect_uri, Path(app.root_path) / "account-data"
        )
        app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_SAMESITE="Lax")
    app.register_blueprint(account_routes)


def account_card() -> dict:
    """Prepare safe UI fields and per-browser form protection."""
    account = current_app.extensions.get("fpl_account")
    if account is None:
        return {"enabled": False}
    if "fpl_browser" not in session:
        session["fpl_browser"] = secrets.token_urlsafe(32)
        session["fpl_csrf"] = secrets.token_urlsafe(32)
    try:
        status = account.status(session["fpl_browser"])
    except AccountError as error:
        return {"enabled": True, "error": str(error)}
    return {"enabled": True, "csrf": session["fpl_csrf"], **status}


def private_account_response(response: Response) -> Response:
    """Keep account pages out of caches and avoid leaking navigation context."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@account_routes.post("/<action>")
def change_account(action: str) -> Response:
    """Handle account forms, returning to the home page after each submission."""
    account = current_app.extensions.get("fpl_account")
    if account is None or action not in {"start", "callback", "cancel", "disconnect"}:
        abort(404)
    csrf = request.form.getlist("csrf")
    expected = session.get("fpl_csrf")
    if (
        not expected
        or len(csrf) != 1
        or not csrf[0].isascii()
        or not secrets.compare_digest(csrf[0], expected)
    ):
        abort(400, "Invalid account form. Reload the home page and try again.")

    browser = session["fpl_browser"]
    try:
        if action == "start":
            account.start(browser)
        elif action == "callback":
            callbacks = request.form.getlist("callback_url")
            account.complete(browser, callbacks[0] if len(callbacks) == 1 else "")
            flash("FPL account connected. Live squad verified.", "success")
        elif action == "cancel":
            account.cancel(browser)
            flash("FPL sign-in cancelled.", "info")
        else:
            account.disconnect()
            flash("FPL account disconnected.", "success")
    except AccountError as error:
        flash(str(error), "warning")

    return redirect(url_for("index"), code=303)


account_routes.after_request(private_account_response)
