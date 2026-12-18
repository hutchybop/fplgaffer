"""Flask forms for the single-user FPL connection."""

import os
import secrets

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
from pymongo import MongoClient, ReadPreference, WriteConcern
from pymongo.errors import PyMongoError
from pymongo.read_concern import ReadConcern

from config.fpl_account import (
    ACCOUNT_COLLECTION,
    AccountError,
    FPLAccount,
    valid_redirect_uri,
)
from models.squad_snapshot import format_sync_time

account_routes = Blueprint("fpl_account", __name__, url_prefix="/account")


def init_account(app: Flask, secret: str) -> None:
    """Enable the account card only with complete operator configuration."""
    client_id = os.getenv("FPL_OIDC_CLIENT_ID", "").strip()
    redirect_uri = os.getenv("FPL_OIDC_REDIRECT_URI", "").strip()
    mongo_uri = os.getenv("MONGODB_URI", "").strip()
    app.register_blueprint(account_routes)
    if not (mongo_uri and client_id and valid_redirect_uri(redirect_uri)):
        return
    if len(secret) < 32:
        return

    client = None
    try:
        client = MongoClient(
            mongo_uri,
            connect=False,
            connectTimeoutMS=3000,
            serverSelectionTimeoutMS=3000,
            timeoutMS=3000,
            tls=True,
            tlsInsecure=False,
        )
        database = client.get_default_database(
            read_preference=ReadPreference.PRIMARY,
            read_concern=ReadConcern("majority"),
            write_concern=WriteConcern(w="majority"),
        )
    except (PyMongoError, ValueError):
        if client is not None:
            client.close()
        app.extensions["fpl_account_config_error"] = (
            "The account store configuration is invalid. Check MONGODB_URI."
        )
        return

    app.extensions["fpl_account"] = FPLAccount(
        client_id, redirect_uri, database[ACCOUNT_COLLECTION]
    )
    app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_SAMESITE="Lax")


def account_card() -> dict:
    """Prepare safe UI fields and per-browser form protection."""
    account = current_app.extensions.get("fpl_account")
    if account is None:
        error = current_app.extensions.get("fpl_account_config_error")
        if error:
            return {"enabled": True, "error": error}
        return {"enabled": False}
    if "fpl_browser" not in session:
        session["fpl_browser"] = secrets.token_urlsafe(32)
        session["fpl_csrf"] = secrets.token_urlsafe(32)
    try:
        status = account.status(session["fpl_browser"])
    except AccountError as error:
        return {"enabled": True, "error": str(error)}
    if status["last_synced"] is not None:
        status["last_synced"] = format_sync_time(status["last_synced"])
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
