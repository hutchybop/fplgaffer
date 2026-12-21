"""Session-bound protection for operator forms."""

import secrets

from flask import abort, request, session


def csrf_token() -> str:
    if "fpl_csrf" not in session:
        session["fpl_csrf"] = secrets.token_urlsafe(32)
    return session["fpl_csrf"]


def require_csrf(form: str) -> None:
    tokens = request.form.getlist("csrf")
    expected = session.get("fpl_csrf")
    if (
        not expected
        or len(tokens) != 1
        or not tokens[0].isascii()
        or not secrets.compare_digest(tokens[0], expected)
    ):
        abort(400, f"Invalid {form} form. Reload the home page and try again.")
