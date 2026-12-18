"""Single-account, read-only FPL connection and its private local store."""

import base64
import hashlib
import os
import re
import secrets
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Iterator, Tuple
from urllib.parse import SplitResult, parse_qsl, urlencode, urlsplit

import requests

PL_ORIGIN = "account.premierleague.com"
FPL_ORIGIN = "fantasy.premierleague.com"
DISCOVERY_URL = f"https://{PL_ORIGIN}/as/.well-known/openid-configuration"
FPL_API = f"https://{FPL_ORIGIN}/api"
CALLBACK_PATHS = ("/a/login", "/en/a/login")
FLOW_TTL = 600
INACTIVE_FLOW = "That sign-in attempt is missing, expired or already used. Start again."


class AccountError(Exception):
    """A fixed, user-facing message with no upstream or account details."""


def _https_url(value: str, host: str) -> SplitResult:
    """Parse an HTTPS URL on exactly the expected origin."""
    if not isinstance(value, str) or re.search(r"[\s\\\x00-\x1f\x7f]", value):
        raise ValueError
    url = urlsplit(value)
    if url.scheme != "https" or url.netloc.lower() not in (host, f"{host}:443"):
        raise ValueError
    return url


def valid_redirect_uri(value: str) -> bool:
    """Check that the configured URI is one of the supported FPL callbacks."""
    try:
        url = _https_url(value, FPL_ORIGIN)
        return url.path in CALLBACK_PATHS and "?" not in value and "#" not in value
    except ValueError:
        return False


def _callback(value: str) -> Tuple[str, bytes]:
    """Extract code and state from a full FPL callback, without fetching it."""
    try:
        value = value.strip()
        if (
            len(value) > 8192
            or "#" in value
            or re.search(r"%(?![0-9a-fA-F]{2})", value)
        ):
            raise ValueError
        url = _https_url(value, FPL_ORIGIN)
        if url.path not in CALLBACK_PATHS:
            raise ValueError
        pairs = parse_qsl(
            url.query,
            keep_blank_values=True,
            strict_parsing=True,
            errors="strict",
            max_num_fields=16,
            separator="&",
        )
        params = dict(pairs)
        if (
            len(params) != len(pairs)
            or "error" in params
            or not params.get("code")
            or not params.get("state")
            or re.search(r"\s", params["code"] + params["state"])
            or any(
                not name or re.search(r"[\x00-\x1f\x7f]", name + item)
                for name, item in pairs
            )
        ):
            raise ValueError
        return params["code"], params["state"].encode("ascii")
    except ValueError:
        raise AccountError("Paste the full Premier League sign-in address.") from None


def _request_json(method: str, url: str, failure: str, **kwargs: Any) -> dict:
    """Read an upstream JSON object, replacing all upstream errors with safe text."""
    try:
        response = requests.request(
            method, url, allow_redirects=False, timeout=15, **kwargs
        )
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (requests.RequestException, ValueError):
        raise AccountError(failure) from None


class FPLAccount:
    """Manage a verified entry and at most one pending browser sign-in."""

    def __init__(self, client_id: str, redirect_uri: str, directory: Path) -> None:
        self.client_id = client_id
        self.redirect_uri = redirect_uri
        self.directory = directory

    @contextmanager
    def _store(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        """Open the owner-only store, serializing changes across Gunicorn workers."""
        try:
            self.directory.mkdir(mode=0o700, exist_ok=True)
            directory = self.directory.lstat()
            if (
                not stat.S_ISDIR(directory.st_mode)
                or directory.st_uid != os.getuid()
                or directory.st_mode & 0o077
            ):
                raise PermissionError
            path = self.directory / "account.sqlite3"
            fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                file = os.fstat(fd)
                if (
                    not stat.S_ISREG(file.st_mode)
                    or file.st_uid != os.getuid()
                    or file.st_mode & 0o077
                ):
                    raise PermissionError
            finally:
                os.close(fd)

            with closing(sqlite3.connect(path)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA secure_delete = ON")
                db.execute("""CREATE TABLE IF NOT EXISTS connection (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        entry_id INTEGER NOT NULL, access_token TEXT NOT NULL,
                        refresh_token TEXT, expires_at INTEGER, client_id TEXT NOT NULL
                    )""")
                db.execute("""CREATE TABLE IF NOT EXISTS pending (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        browser TEXT NOT NULL, state TEXT NOT NULL, verifier TEXT,
                        authorize_url TEXT NOT NULL, token_endpoint TEXT NOT NULL,
                        client_id TEXT NOT NULL, redirect_uri TEXT NOT NULL,
                        expires_at INTEGER NOT NULL
                    )""")
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        except (OSError, sqlite3.Error):
            raise AccountError("The private account store is unavailable.") from None

    def status(self, browser: str) -> dict:
        """Return the account card fields without exposing stored credentials."""
        with self._store() as db:
            connection = db.execute(
                "SELECT entry_id, expires_at FROM connection"
            ).fetchone()
            pending = db.execute(
                """SELECT authorize_url FROM pending
                   WHERE browser = ? AND client_id = ? AND redirect_uri = ?
                     AND verifier IS NOT NULL AND expires_at > ?""",
                (browser, self.client_id, self.redirect_uri, time.time()),
            ).fetchone()
        expires_at = connection["expires_at"] if connection else None
        return {
            "entry_id": connection["entry_id"] if connection else None,
            "expired": expires_at is not None and expires_at <= time.time(),
            "authorize_url": pending["authorize_url"] if pending else None,
        }

    def start(self, browser: str) -> None:
        """Create a fresh, short-lived PKCE transaction for this browser."""
        failure = "Premier League sign-in is unavailable. Try again."
        discovery = _request_json("GET", DISCOVERY_URL, failure)
        try:
            authorize = discovery["authorization_endpoint"]
            token_endpoint = discovery["token_endpoint"]
            for endpoint in (authorize, token_endpoint):
                url = _https_url(endpoint, PL_ORIGIN)
                if (
                    not url.path.startswith("/as/")
                    or "?" in endpoint
                    or "#" in endpoint
                ):
                    raise ValueError
        except (KeyError, ValueError):
            raise AccountError(failure) from None

        verifier = secrets.token_urlsafe(64)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .decode("ascii")
            .rstrip("=")
        )
        state = secrets.token_urlsafe(32)
        params = urlencode(
            {
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "response_type": "code",
                "scope": "openid profile email offline_access",
                "state": state,
                "nonce": secrets.token_urlsafe(32),
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        with self._store(write=True) as db:
            db.execute(
                "INSERT OR REPLACE INTO pending VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    browser,
                    state,
                    verifier,
                    f"{authorize}?{params}",
                    token_endpoint,
                    self.client_id,
                    self.redirect_uri,
                    int(time.time()) + FLOW_TTL,
                ),
            )

    def complete(self, browser: str, value: str) -> None:
        """Consume the transaction and replace the saved account after validation."""
        code, state = _callback(value)
        with self._store(write=True) as db:
            flow = db.execute(
                """SELECT * FROM pending
                   WHERE browser = ? AND client_id = ? AND redirect_uri = ?
                     AND verifier IS NOT NULL AND expires_at > ?""",
                (browser, self.client_id, self.redirect_uri, time.time()),
            ).fetchone()
            if flow is None:
                raise AccountError(INACTIVE_FLOW)
            if not secrets.compare_digest(state, flow["state"].encode("ascii")):
                raise AccountError("This address does not match your sign-in attempt.")
            # Commit before making network calls so a retry cannot exchange again.
            db.execute("UPDATE pending SET verifier = NULL WHERE id = 1")

        failure = "Could not complete Premier League sign-in. Start again."
        tokens = _request_json(
            "POST",
            flow["token_endpoint"],
            failure,
            data={
                "grant_type": "authorization_code",
                "client_id": flow["client_id"],
                "redirect_uri": flow["redirect_uri"],
                "code": code,
                "code_verifier": flow["verifier"],
            },
        )
        access = tokens.get("access_token")
        refresh = tokens.get("refresh_token")
        if (
            not isinstance(access, str)
            or not re.fullmatch(r"[!-~]+", access)
            or (refresh is not None and (not isinstance(refresh, str) or not refresh))
        ):
            raise AccountError(failure)
        lifetime = tokens.get("expires_in")
        expires_at = (
            int(time.time()) + lifetime
            if type(lifetime) is int and 0 <= lifetime < 2**53
            else None
        )
        entry_id = self._verify_entry(access)

        with self._store(write=True) as db:
            # Cancel, disconnect or a newer attempt may have superseded this read.
            if not db.execute(
                "DELETE FROM pending WHERE state = ? AND verifier IS NULL",
                (flow["state"],),
            ).rowcount:
                raise AccountError(INACTIVE_FLOW)
            db.execute(
                "INSERT OR REPLACE INTO connection VALUES (1, ?, ?, ?, ?, ?)",
                (entry_id, access, refresh, expires_at, flow["client_id"]),
            )

    def _verify_entry(self, access: str) -> int:
        """Verify account ownership and a usable live squad using read-only calls."""
        headers = {"x-api-authorization": f"Bearer {access}"}
        failure = "Could not verify the FPL account. Start again."
        me = _request_json("GET", f"{FPL_API}/me/", failure, headers=headers)
        player = me.get("player")
        entry = player.get("entry") if isinstance(player, dict) else None
        if type(entry) is not int or not 0 < entry < 2**53:
            raise AccountError("No FPL team was found for this account.")

        failure = "Could not verify the live FPL squad. Start again."
        team = _request_json(
            "GET", f"{FPL_API}/my-team/{entry}/", failure, headers=headers
        )
        picks = team.get("picks")
        if not isinstance(picks, list) or len(picks) != 15:
            raise AccountError(failure)
        elements = [pick.get("element") for pick in picks if isinstance(pick, dict)]
        if (
            len(elements) != 15
            or any(type(element) is not int or element <= 0 for element in elements)
            or len(set(elements)) != 15
        ):
            raise AccountError(failure)
        return entry

    def cancel(self, browser: str) -> None:
        """Discard the browser's pending connection without changing the account."""
        with self._store(write=True) as db:
            db.execute("DELETE FROM pending WHERE browser = ?", (browser,))

    def disconnect(self) -> None:
        """Remove the local connection and invalidate pending work."""
        with self._store(write=True) as db:
            db.execute("DELETE FROM pending")
            db.execute("DELETE FROM connection")
