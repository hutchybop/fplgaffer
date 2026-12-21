"""Single-account, read-only FPL connection backed by MongoDB."""

import base64
import hashlib
import re
import secrets
import time
from contextlib import contextmanager
from typing import Any, Iterator, Optional, Tuple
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
REFRESH_AHEAD = 120
RENEWAL_STALE = 90
RENEWAL_WAIT = 2
INACTIVE_FLOW = "That sign-in attempt is missing, expired or already used. Start again."
STORE_UNAVAILABLE = "The private account store is unavailable. Try again."
RENEWAL_UNAVAILABLE = "Could not renew FPL access. Try again or use public picks."
RENEWAL_INTERRUPTED = (
    "FPL renewal could not be confirmed. Reconnect to use Live account."
)
SESSION_ENDED = "FPL rejected the saved connection. Reconnect to use Live account."
CONNECTION_CHANGED = "The FPL connection changed. Try again."
ACCOUNT_COLLECTION = "fpl_account"
ACCOUNT_ID = "single-account"


class AccountError(Exception):
    """A fixed, user-facing message with no upstream or account details."""


class AccountAccessError(AccountError):
    """The saved connection needs to be established again."""


class _BearerRejected(Exception):
    """FPL rejected the credential on a live read."""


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
    detect_bearer_rejection: bool = False,
    refreshing: bool = False,
    **kwargs: Any,
) -> dict:
    """Read an upstream JSON object, replacing all upstream errors with safe text."""
    try:
        response = requests.request(
            method, url, allow_redirects=False, timeout=15, **kwargs
        )
    except requests.RequestException:
        raise AccountError(failure) from None
    try:
        if detect_bearer_rejection:
            # A bare 401 rejects the credential; an ordinary 403 does not
            # indicate expiry. Accept an explicit Bearer invalid_token either way.
            if response.status_code == 401 or (
                response.status_code == 403
                and re.search(
                    r'^Bearer\s+(?:.*?,\s*)?error\s*=\s*"?invalid_token\b',
                    response.headers.get("WWW-Authenticate", ""),
                    re.IGNORECASE,
                )
            ):
                raise _BearerRejected
        if refreshing and response.status_code in (400, 401):
            error = response.json()
            if isinstance(error, dict) and error.get("error") in (
                "invalid_grant",
                "invalid_client",
                "unauthorized_client",
                "unsupported_grant_type",
            ):
                raise AccountAccessError(SESSION_ENDED)
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (requests.RequestException, ValueError):
        if refreshing and response.status_code == 200:
            raise AccountAccessError(RENEWAL_INTERRUPTED) from None
        raise AccountError(failure) from None


def _token_fields(payload: dict, started_at: float, failure: AccountError) -> dict:
    """Keep only validated credential fields and an optional expiry."""
    access = payload.get("access_token")
    refresh = payload.get("refresh_token")
    lifetime = payload.get("expires_in")
    if not isinstance(access, str) or not re.fullmatch(r"[!-~]+", access):
        raise failure
    fields = {
        "access_token": access,
        "expires_at": (
            started_at + lifetime
            if type(lifetime) is int and 0 <= lifetime < 2**53
            else None
        ),
    }
    if "refresh_token" in payload:
        if not isinstance(refresh, str) or not re.fullmatch(r"[!-~]+", refresh):
            raise failure
        fields["refresh_token"] = refresh
    return fields


def _due(connection: dict, now: float) -> bool:
    """Check the local pre-expiry window; unknown expiry relies on FPL rejection."""
    expiry = connection.get("expires_at")
    return expiry is not None and expiry <= now + REFRESH_AHEAD


def _connection_filter(connection: dict) -> dict:
    """Fence writes by sign-in and credential revision, including Phase 1 records."""
    return {
        "_id": ACCOUNT_ID,
        "connection": {"$exists": True},
        "connection.generation": connection.get("generation"),
        "connection.revision": connection.get("revision"),
    }


def _oidc_endpoints(failure: str) -> Tuple[str, str]:
    """Resolve PL endpoints from discovery and enforce the expected HTTPS origin."""
    discovery = _request_json("GET", DISCOVERY_URL, failure)
    try:
        authorize = discovery["authorization_endpoint"]
        token = discovery["token_endpoint"]
        for endpoint in (authorize, token):
            _validate_endpoint(endpoint)
    except (KeyError, ValueError):
        raise AccountError(failure) from None
    return authorize, token


def _validate_endpoint(endpoint: str) -> None:
    """Never send credentials to a different origin, query or fragment."""
    url = _https_url(endpoint, PL_ORIGIN)
    if not url.path.startswith("/as/") or "?" in endpoint or "#" in endpoint:
        raise ValueError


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
                        "connection.expires_at": 1,
                        "connection.last_synced": 1,
                        "connection.client_id": 1,
                        "connection.redirect_uri": 1,
                        "connection.renewal.started_at": 1,
                        "connection.reconnect_needed": 1,
                        "connection.refresh_token": 1,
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
        notice = None
        if not connection:
            state = "Disconnected"
        elif self._settings_changed(connection) or connection.get("reconnect_needed"):
            state = "Reconnect needed"
        elif self._renewal_stale(connection, now):
            state, notice = "Reconnect needed", RENEWAL_INTERRUPTED
        elif (
            expires_at is not None
            and expires_at <= now
            and not connection.get("refresh_token")
        ):
            state = "Reconnect needed"
        elif _due(connection, now):
            state = "Expiring soon"
            notice = (
                "Reconnect when access expires; PL did not provide a refresh token."
                if not connection.get("refresh_token")
                else "The next live analysis will try to renew saved access."
            )
        else:
            state = "Connected"
        same_attempt = (
            pending.get("browser") == browser
            and pending.get("client_id") == self.client_id
            and pending.get("redirect_uri") == self.redirect_uri
        )
        return {
            "state": state,
            "notice": notice,
            "has_connection": bool(connection),
            "live_available": state in ("Connected", "Expiring soon"),
            "last_synced": connection.get("last_synced"),
            "authorize_url": pending.get("authorize_url") if same_attempt else None,
        }

    def start(self, browser: str) -> None:
        """Create a fresh, short-lived PKCE transaction for this browser."""
        failure = "Premier League sign-in is unavailable. Try again."
        authorize, token_endpoint = _oidc_endpoints(failure)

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
        started_at = time.time()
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
        credentials = _token_fields(tokens, started_at, AccountError(failure))
        snapshot = self._verify_entry(credentials["access_token"])

        connection = {
            **credentials,
            "entry_id": snapshot.entry_id,
            "client_id": flow["client_id"],
            "redirect_uri": flow["redirect_uri"],
            "token_endpoint": flow["token_endpoint"],
            "generation": secrets.token_hex(16),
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
        detect_bearer_rejection: bool = False,
    ) -> SquadSnapshot:
        """Read and normalize the editable squad for a verified entry."""
        team = _request_json(
            "GET",
            f"{FPL_API}/my-team/{entry}/",
            failure,
            detect_bearer_rejection=detect_bearer_rejection,
            headers={"x-api-authorization": f"Bearer {access}"},
        )
        try:
            return SquadSnapshot.from_fpl(team, "live", entry, time.time())
        except InvalidSquad:
            raise AccountError(
                f"{failure} Lineup unavailable: FPL returned invalid picks."
            ) from None

    def _read_connection(self) -> Optional[dict]:
        """Read the current connection from the primary."""
        with self._store() as collection:
            saved = collection.find_one({"_id": ACCOUNT_ID}, {"connection": 1})
        return (saved or {}).get("connection")

    def _settings_changed(self, connection: dict) -> bool:
        """Recognize saved settings, allowing records predating redirect storage."""
        return (
            connection["client_id"] != self.client_id
            or connection.get("redirect_uri", self.redirect_uri) != self.redirect_uri
        )

    @staticmethod
    def _renewal_stale(connection: dict, now: float) -> bool:
        """Recognize a potentially spent refresh token after an interrupted renewal."""
        renewal = connection.get("renewal")
        return renewal is not None and renewal["started_at"] + RENEWAL_STALE <= now

    def _require_access(self, connection: Optional[dict]) -> None:
        """Reject a missing or unusable saved session with fixed recovery text."""
        if not connection:
            raise AccountAccessError("Connect your FPL account to use Live account.")
        if self._settings_changed(connection):
            raise AccountAccessError(
                "FPL sign-in settings changed. Reconnect to use it."
            )
        if connection.get("reconnect_needed"):
            raise AccountAccessError(SESSION_ENDED)
        if self._renewal_stale(connection, time.time()):
            raise AccountAccessError(RENEWAL_INTERRUPTED)

    def _reject_connection(self, match: dict) -> None:
        """Record definitive session loss while preserving the last sync timestamp."""
        with self._store() as collection:
            result = collection.update_one(
                match,
                {
                    "$set": {"connection.reconnect_needed": True},
                    "$unset": {
                        "connection.renewal": "",
                        "connection.access_token": "",
                        "connection.refresh_token": "",
                    },
                },
            )
        if not result.matched_count:
            raise AccountAccessError(CONNECTION_CHANGED)

    def _renew(self, observed: dict, *, after_rejection: bool = False) -> dict:
        """Reuse a worker's rotation or atomically claim the right to renew."""
        wait_until = time.monotonic() + RENEWAL_WAIT
        connection = observed
        while True:
            if not connection or connection.get("generation") != observed.get(
                "generation"
            ):
                raise AccountAccessError(CONNECTION_CHANGED)
            self._require_access(connection)
            now = time.time()
            match = {
                **_connection_filter(connection),
                "connection.renewal": {"$exists": False},
                "connection.reconnect_needed": {"$exists": False},
            }
            if not connection.get("renewal"):
                if connection.get("revision") != observed.get("revision"):
                    return connection
                forced = after_rejection
                if not forced and not _due(connection, now):
                    return connection
                if not connection.get("refresh_token"):
                    if forced:
                        self._reject_connection(match)
                        raise AccountAccessError(SESSION_ENDED)
                    if connection["expires_at"] <= now:
                        raise AccountAccessError(
                            "Saved FPL access expired. Reconnect to use it."
                        )
                    return connection
                claim = {"owner": secrets.token_hex(16), "started_at": now}
                with self._store() as collection:
                    result = collection.update_one(
                        match, {"$set": {"connection.renewal": claim}}
                    )
                if result.matched_count:
                    return self._exchange_refresh(connection, claim["owner"])
            if time.monotonic() >= wait_until:
                raise AccountError("FPL access is being renewed. Try again shortly.")
            time.sleep(0.1)
            connection = self._read_connection()

    def _exchange_refresh(self, connection: dict, owner: str) -> dict:
        """Exchange once, then durably commit the new credentials under the claim."""
        match = {**_connection_filter(connection), "connection.renewal.owner": owner}
        try:
            endpoint = connection.get("token_endpoint")
            if endpoint is None:
                _, endpoint = _oidc_endpoints(RENEWAL_UNAVAILABLE)
            try:
                _validate_endpoint(endpoint)
            except ValueError:
                raise AccountAccessError(RENEWAL_INTERRUPTED) from None
            started_at = time.time()
            payload = _request_json(
                "POST",
                endpoint,
                RENEWAL_UNAVAILABLE,
                refreshing=True,
                data={
                    "grant_type": "refresh_token",
                    "client_id": self.client_id,
                    "refresh_token": connection["refresh_token"],
                },
            )
            updates = _token_fields(
                payload, started_at, AccountAccessError(RENEWAL_INTERRUPTED)
            )
        except AccountAccessError:
            self._reject_connection(match)
            raise
        except AccountError:
            with self._store() as collection:
                collection.update_one(match, {"$unset": {"connection.renewal": ""}})
            raise

        updates.update(token_endpoint=endpoint, revision=owner)
        try:
            result = self.collection.update_one(
                match,
                {
                    "$set": {
                        f"connection.{field}": value for field, value in updates.items()
                    },
                    "$unset": {"connection.renewal": ""},
                },
            )
        except PyMongoError:
            # The write may have succeeded. Leave the claim in place if it didn't:
            # the previously saved refresh token may already have been spent.
            raise AccountAccessError(RENEWAL_INTERRUPTED) from None
        if not result.matched_count:
            raise AccountAccessError(CONNECTION_CHANGED)
        return {**connection, **updates}

    def renew_if_due(self) -> str:
        """Run the same on-demand renewal check without reading the squad."""
        connection = self._read_connection()
        if connection is None:
            return "Disconnected"
        self._require_access(connection)
        renewed = self._renew(connection)
        if renewed.get("revision") != connection.get("revision"):
            return "FPL access renewed."
        return "No FPL renewal performed."

    def live_snapshot(self) -> SquadSnapshot:
        """Fetch the live squad, allowing one refresh-and-retry on bearer rejection."""
        connection = self._read_connection()
        self._require_access(connection)
        connection = self._renew(connection)

        def read_squad(current: dict) -> SquadSnapshot:
            return self._request_squad(
                current["entry_id"],
                current["access_token"],
                "Could not read the live FPL squad. Try again or use public picks.",
                detect_bearer_rejection=True,
            )

        try:
            snapshot = read_squad(connection)
        except _BearerRejected:
            connection = self._renew(connection, after_rejection=True)
            try:
                snapshot = read_squad(connection)
            except _BearerRejected:
                self._reject_connection(
                    {
                        **_connection_filter(connection),
                        "connection.renewal": {"$exists": False},
                    }
                )
                raise AccountAccessError(SESSION_ENDED) from None

        # A concurrent rotation of this sign-in does not invalidate a good read.
        match = _connection_filter(connection)
        del match["connection.revision"]
        with self._store() as collection:
            result = collection.update_one(
                match,
                {"$max": {"connection.last_synced": snapshot.fetched_at}},
            )
        if not result.matched_count:
            raise AccountAccessError(CONNECTION_CHANGED)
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
