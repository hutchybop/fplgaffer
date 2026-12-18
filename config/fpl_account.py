"""Single-account, read-only FPL connection backed by MongoDB."""

import base64
import hashlib
import re
import secrets
import time
from contextlib import contextmanager
from typing import Any, Iterator, Tuple
from urllib.parse import SplitResult, parse_qsl, urlencode, urlsplit

import requests
from pymongo import ReturnDocument
from pymongo.collection import Collection
from pymongo.errors import PyMongoError

from models.squad_snapshot import InvalidSquad, SquadSnapshot

PL_ORIGIN = "account.premierleague.com"
FPL_ORIGIN = "fantasy.premierleague.com"
DISCOVERY_URL = f"https://{PL_ORIGIN}/as/.well-known/openid-configuration"
FPL_API = f"https://{FPL_ORIGIN}/api"
CALLBACK_PATHS = ("/a/login", "/en/a/login")
FLOW_TTL = 600
INACTIVE_FLOW = "That sign-in attempt is missing, expired or already used. Start again."
STORE_UNAVAILABLE = "The private account store is unavailable. Try again."
ACCOUNT_COLLECTION = "fpl_account"
ACCOUNT_ID = "single-account"


class AccountError(Exception):
    """A fixed, user-facing message with no upstream or account details."""


class AccountAccessError(AccountError):
    """The saved connection needs to be established again."""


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


def _request_json(
    method: str,
    url: str,
    failure: str,
    *,
    reconnect_on_denial: bool = False,
    **kwargs: Any,
) -> dict:
    """Read an upstream JSON object, replacing all upstream errors with safe text."""
    try:
        response = requests.request(
            method, url, allow_redirects=False, timeout=15, **kwargs
        )
        if reconnect_on_denial and response.status_code in (401, 403):
            raise AccountAccessError(
                "FPL rejected the saved connection. Reconnect to use Live account."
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

    def __init__(
        self, client_id: str, redirect_uri: str, collection: Collection
    ) -> None:
        self.client_id = client_id
        self.redirect_uri = redirect_uri
        self.collection = collection

    @contextmanager
    def _store(self) -> Iterator[Collection]:
        """Translate MongoDB failures without exposing configuration or commands."""
        try:
            yield self.collection
        except PyMongoError:
            raise AccountError(STORE_UNAVAILABLE) from None

    def status(self, browser: str) -> dict:
        """Return the account card fields without exposing stored credentials."""
        now = time.time()
        with self._store() as collection:
            document = (
                collection.find_one(
                    {"_id": ACCOUNT_ID},
                    {
                        "connection.entry_id": 1,
                        "connection.expires_at": 1,
                        "connection.last_synced": 1,
                        "pending.browser": 1,
                        "pending.client_id": 1,
                        "pending.redirect_uri": 1,
                        "pending.expires_at": 1,
                        "pending.authorize_url": 1,
                    },
                )
                or {}
            )
            pending = document.get("pending", {})
            if pending and pending["expires_at"] <= now:
                # TTL indexes delete entire documents, including saved connections.
                collection.update_one(
                    {"_id": ACCOUNT_ID, "pending.expires_at": {"$lte": now}},
                    {"$unset": {"pending": ""}},
                )
                pending = {}
        connection = document.get("connection", {})
        expires_at = connection.get("expires_at")
        same_attempt = (
            pending.get("browser") == browser
            and pending.get("client_id") == self.client_id
            and pending.get("redirect_uri") == self.redirect_uri
        )
        return {
            "entry_id": connection.get("entry_id"),
            "expired": expires_at is not None and expires_at <= now,
            "last_synced": connection.get("last_synced"),
            "authorize_url": pending.get("authorize_url") if same_attempt else None,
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
        pending = {
            "browser": browser,
            "state": state,
            "verifier": verifier,
            "authorize_url": f"{authorize}?{params}",
            "token_endpoint": token_endpoint,
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "expires_at": int(time.time()) + FLOW_TTL,
        }
        with self._store() as collection:
            collection.update_one(
                {"_id": ACCOUNT_ID}, {"$set": {"pending": pending}}, upsert=True
            )

    def complete(self, browser: str, value: str) -> None:
        """Consume the transaction and replace the saved account after validation."""
        code, state = _callback(value)
        attempt = {
            "_id": ACCOUNT_ID,
            "pending.browser": browser,
            "pending.client_id": self.client_id,
            "pending.redirect_uri": self.redirect_uri,
            "pending.expires_at": {"$gt": time.time()},
            "pending.verifier": {"$exists": True},
        }
        with self._store() as collection:
            current = collection.find_one(attempt, {"pending.state": 1})
            if current is None:
                raise AccountError(INACTIVE_FLOW)
            saved_state = current["pending"]["state"]
            if not secrets.compare_digest(state, saved_state.encode("ascii")):
                raise AccountError("This address does not match your sign-in attempt.")
            # Claim and remove the verifier atomically before making PL requests.
            attempt["pending.expires_at"] = {"$gt": time.time()}
            claimed = collection.find_one_and_update(
                {**attempt, "pending.state": saved_state},
                {
                    "$unset": {
                        "pending.verifier": "",
                        "pending.authorize_url": "",
                        "pending.token_endpoint": "",
                    }
                },
                projection={"pending": 1},
                return_document=ReturnDocument.BEFORE,
            )
            if claimed is None:
                raise AccountError(INACTIVE_FLOW)
        flow = claimed["pending"]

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
        snapshot = self._verify_entry(access)

        connection = {
            "entry_id": snapshot.entry_id,
            "access_token": access,
            "refresh_token": refresh,
            "expires_at": expires_at,
            "client_id": flow["client_id"],
            "last_synced": snapshot.fetched_at,
        }
        with self._store() as collection:
            # A newer attempt, cancellation or disconnect supersedes this read.
            result = collection.update_one(
                {
                    "_id": ACCOUNT_ID,
                    "pending.state": saved_state,
                    "pending.verifier": {"$exists": False},
                    "pending.expires_at": {"$gt": time.time()},
                },
                {"$set": {"connection": connection}, "$unset": {"pending": ""}},
            )
            if not result.matched_count:
                raise AccountError(INACTIVE_FLOW)

    def _verify_entry(self, access: str) -> SquadSnapshot:
        """Verify account ownership and a usable live squad using read-only calls."""
        headers = {"x-api-authorization": f"Bearer {access}"}
        failure = "Could not verify the FPL account. Start again."
        me = _request_json("GET", f"{FPL_API}/me/", failure, headers=headers)
        player = me.get("player")
        entry = player.get("entry") if isinstance(player, dict) else None
        if type(entry) is not int or not 0 < entry < 2**53:
            raise AccountError("No FPL team was found for this account.")

        failure = "Could not verify the live FPL squad. Start again."
        return self._request_squad(entry, access, failure)

    def _request_squad(
        self,
        entry: int,
        access: str,
        failure: str,
        *,
        reconnect_on_denial: bool = False,
    ) -> SquadSnapshot:
        """Read and normalize the editable squad for a verified entry."""
        team = _request_json(
            "GET",
            f"{FPL_API}/my-team/{entry}/",
            failure,
            reconnect_on_denial=reconnect_on_denial,
            headers={"x-api-authorization": f"Bearer {access}"},
        )
        try:
            return SquadSnapshot.from_fpl(team, "live", entry, time.time())
        except InvalidSquad:
            raise AccountError(failure) from None

    def live_snapshot(self) -> SquadSnapshot:
        """Fetch fresh picks without re-reading /me/ or changing FPL state."""
        with self._store() as collection:
            saved = collection.find_one({"_id": ACCOUNT_ID}, {"connection": 1})
        connection = (saved or {}).get("connection")
        if not connection:
            raise AccountAccessError("Connect your FPL account to use Live account.")

        expires_at = connection.get("expires_at")
        if expires_at is not None and expires_at <= time.time():
            raise AccountAccessError("Saved FPL access expired. Reconnect to use it.")
        if connection["client_id"] != self.client_id:
            raise AccountAccessError(
                "FPL sign-in settings changed. Reconnect to use it."
            )

        entry = connection["entry_id"]
        access = connection["access_token"]
        snapshot = self._request_squad(
            entry,
            access,
            "Could not read the live FPL squad. Try again or use public picks.",
            reconnect_on_denial=True,
        )
        with self._store() as collection:
            result = collection.update_one(
                {
                    "_id": ACCOUNT_ID,
                    "connection.entry_id": entry,
                    "connection.access_token": access,
                    "connection.client_id": self.client_id,
                },
                {"$max": {"connection.last_synced": snapshot.fetched_at}},
            )
        if not result.matched_count:
            raise AccountAccessError("The FPL connection changed. Try again.")
        return snapshot

    def cancel(self, browser: str) -> None:
        """Discard the browser's pending connection without changing the account."""
        with self._store() as collection:
            collection.update_one(
                {"_id": ACCOUNT_ID, "pending.browser": browser},
                {"$unset": {"pending": ""}},
            )

    def disconnect(self) -> None:
        """Remove the saved connection and pending sign-in in one operation."""
        with self._store() as collection:
            collection.delete_one({"_id": ACCOUNT_ID})
