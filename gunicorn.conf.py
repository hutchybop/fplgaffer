"""Gunicorn settings used by the Docker entry point."""

import os
import secrets

_session_key = secrets.token_hex(32)


def post_fork(server, worker):
    # Share a fallback across workers without enabling a connected account.
    os.environ["FPLGAFFER_SESSION_KEY"] = _session_key
