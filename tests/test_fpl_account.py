import base64
import hashlib
import re
import time
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from pathlib import Path
from threading import Event
from typing import Any
from unittest.mock import Mock
from urllib.parse import parse_qs, urlencode, urlsplit

import mongomock
import pytest
import requests
from flask import Flask
from flask.testing import FlaskClient
from pymongo import MongoClient
from pymongo.collection import Collection
from pymongo.errors import AutoReconnect

import web
from ai import ai_advisor
from config import account_views, fpl_account, renew_fpl
from config.account_views import init_account

CLIENT_ID = "test-web-client"
REDIRECT_URI = "https://fantasy.premierleague.com/a/login"
AUTHORIZE = "https://account.premierleague.com/as/authorize"
TOKEN_URL = "https://account.premierleague.com/as/token"
BASE_URL = "https://gaffer.test"
CODE = "synthetic-one-time-code"
ENTRY = 900001
PUBLIC_ENTRY = 900002
ACCESS = "synthetic-access-token"
REFRESH = "synthetic-refresh-token"
PROFILE = "synthetic-profile@example.test"
ID_TOKEN = "synthetic-id-token"
MONGO_URI = "mongodb://mongo.example.test/fplgaffer_test"
ME = {"player": {"entry": ENTRY, "email": PROFILE}}
PICKS = [{"element": element} for element in range(1, 16)]
PUBLIC_PICKS = {"entry_history": {"bank": 15}, "picks": PICKS}
BOOTSTRAP = {
    "events": [{"id": 8, "is_current": True}, {"id": 9, "is_next": True}],
    "teams": [{"id": 1, "short_name": "TST", "strength": 3}],
    "elements": [
        {
            "id": element,
            "web_name": f"Test player {element}",
            "element_type": (element % 4) + 1,
            "team": 1,
            "now_cost": 50,
            "minutes": element * 30,
            "total_points": element * 2,
        }
        for element in range(1, 17)
    ],
}
MOCKED_RESPONSES = {
    ("GET", fpl_account.DISCOVERY_URL): {
        "authorization_endpoint": AUTHORIZE,
        "token_endpoint": TOKEN_URL,
    },
    ("POST", TOKEN_URL): {
        "access_token": ACCESS,
        "refresh_token": REFRESH,
        "expires_in": 3600,
        "id_token": ID_TOKEN,
    },
    ("GET", f"{fpl_account.FPL_API}/me/"): ME,
    ("GET", f"{fpl_account.FPL_API}/my-team/{ENTRY}/"): {"picks": PICKS},
    ("GET", web.constants.BOOTSTRAP_URL): BOOTSTRAP,
    ("GET", web.constants.FIXTURE_URL): [],
    ("GET", f"{fpl_account.FPL_API}/entry/{PUBLIC_ENTRY}/event/8/picks/"): PUBLIC_PICKS,
}


def _reply(data: Any = None, status: int = 200) -> Mock:
    response = Mock(status_code=status)
    response.json.return_value = data
    if status >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(
            f"synthetic upstream failure: {ACCESS} {CODE} {PROFILE}"
        )
    return response


@pytest.fixture
def upstream(monkeypatch: pytest.MonkeyPatch) -> tuple:
    responses = {key: _reply(data) for key, data in MOCKED_RESPONSES.items()}

    def request(method: str, url: str, **kwargs: Any) -> Mock:
        return responses[(method, url)]

    mocked = Mock(side_effect=request)
    monkeypatch.setattr(requests, "request", mocked)
    monkeypatch.setattr(requests, "get", lambda url, **kw: mocked("GET", url, **kw))
    return responses, mocked


@pytest.fixture
def mongo(monkeypatch: pytest.MonkeyPatch) -> Collection:
    client = mongomock.MongoClient(MONGO_URI)
    monkeypatch.setattr(account_views, "MongoClient", Mock(return_value=client))
    return client.fplgaffer_test[fpl_account.ACCOUNT_COLLECTION]


@pytest.fixture
def app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, upstream: tuple, mongo: Collection
) -> Flask:
    monkeypatch.setenv("FPL_OIDC_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("FPL_OIDC_REDIRECT_URI", REDIRECT_URI)
    monkeypatch.setenv("MONGODB_URI", MONGO_URI)
    secret = "test-only-flask-signing-key-with-32-characters"
    configured = Flask("test-account-config", root_path=str(tmp_path))
    init_account(configured, secret)
    monkeypatch.setitem(
        web.app.extensions, "fpl_account", configured.extensions["fpl_account"]
    )
    monkeypatch.setitem(web.app.config, "SECRET_KEY", secret)
    monkeypatch.setitem(web.app.config, "SESSION_COOKIE_SECURE", True)
    monkeypatch.setitem(web.app.config, "TESTING", True)
    monkeypatch.setattr(web, "_nav_deadline_cache", {"timestamp": 0, "data": {}})
    monkeypatch.setattr(web.constants, "TEAM_ID", str(PUBLIC_ENTRY))
    monkeypatch.chdir(tmp_path)
    return web.app


def _home(client: FlaskClient) -> str:
    response = client.get("/", base_url=BASE_URL)
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _csrf(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def _post(client: FlaskClient, action: str, csrf: str, **fields: str) -> str:
    response = client.post(
        f"/account/{action}",
        base_url=BASE_URL,
        data={"csrf": csrf, **fields},
        follow_redirects=True,
    )
    assert response.history[0].status_code == 303
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    return response.get_data(as_text=True)


def _start(client: FlaskClient) -> tuple:
    csrf = _csrf(_home(client))
    html = _post(client, "start", csrf)
    url = unescape(re.search(r'href="([^"]+)" target="_blank"', html).group(1))
    assert url.startswith(f"{AUTHORIZE}?")
    return csrf, parse_qs(urlsplit(url).query)


def _callback(state: str, origin: str = REDIRECT_URI) -> str:
    return f"{origin}?{urlencode({'state': state, 'code': CODE})}"


@pytest.mark.parametrize("path", ["/a/login", "/en/a/login"])
def test_connect_and_persist(
    app: Flask, upstream: tuple, mongo: Collection, path: str
) -> None:
    client = app.test_client()
    csrf, params = _start(client)
    assert params["client_id"] == [CLIENT_ID]
    assert params["redirect_uri"] == [REDIRECT_URI]
    assert params["code_challenge_method"] == ["S256"]
    pasted = _callback(params["state"][0], f"https://{fpl_account.FPL_ORIGIN}{path}")
    html = _post(client, "callback", csrf, callback_url=pasted)
    assert "Live squad verified" in html
    assert "<strong>Connected</strong>" in html
    assert "Reconnect" in html

    _, mocked = upstream
    auth_calls = [
        call
        for call in mocked.call_args_list
        if call.args[1] != web.constants.BOOTSTRAP_URL
    ]
    assert [call.args for call in auth_calls] == list(MOCKED_RESPONSES)[:4]
    assert all(call.kwargs["allow_redirects"] is False for call in auth_calls)
    exchange = auth_calls[1].kwargs["data"]
    assert exchange["grant_type"] == "authorization_code"
    assert exchange["redirect_uri"] == REDIRECT_URI
    assert exchange["code"] == CODE
    verifier = exchange["code_verifier"]
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    assert params["code_challenge"] == [challenge]
    for call in auth_calls[2:]:
        assert call.kwargs["headers"] == {"x-api-authorization": f"Bearer {ACCESS}"}
    with client.session_transaction(base_url=BASE_URL) as cookie:
        assert set(cookie) == {"fpl_browser", "fpl_csrf"}
    for secret in (CODE, ACCESS, REFRESH, PROFILE, ID_TOKEN, verifier, str(ENTRY)):
        assert secret not in html
        assert secret not in str(cookie)

    document = mongo.find_one({"_id": fpl_account.ACCOUNT_ID})
    assert set(document) == {"_id", "connection"}
    connection = document["connection"]
    assert set(connection) == {
        "entry_id",
        "client_id",
        "access_token",
        "refresh_token",
        "expires_at",
        "last_synced",
        "generation",
        "token_endpoint",
        "redirect_uri",
    }
    assert connection["last_synced"] > 0
    assert connection["access_token"] == ACCESS
    assert connection["refresh_token"] == REFRESH
    assert all(
        secret not in str(document) for secret in (PROFILE, ID_TOKEN, CODE, verifier)
    )

    restarted_app = Flask("restarted-app")
    init_account(restarted_app, app.secret_key)
    restarted = restarted_app.extensions["fpl_account"]
    assert restarted.status("fresh-browser")["state"] == "Connected"

    html = _post(client, "disconnect", csrf)
    assert "Connect FPL Account" in html
    assert "<strong>Disconnected</strong>" in html
    assert restarted.status("fresh-browser")["state"] == "Disconnected"
    assert mongo.count_documents({}) == 0


@pytest.mark.parametrize(
    "address",
    [
        "https://fantasy.premierleague.com.example.test/a/login?{query}",
        "https://fantasy.premierleague.com@outside.test/a/login?{query}",
        "https://user@fantasy.premierleague.com/a/login?{query}",
        "http://fantasy.premierleague.com/a/login?{query}",
        "https://fantasy.premierleague.com:444/a/login?{query}",
        "https://fantasy.premierleague.com/another/path?{query}",
        "https://fantasy.premierleague.com/a/%6cogin?{query}",
        "/a/login?{query}",
        "?{query}",
        f"{REDIRECT_URI}?code=duplicate&{{query}}",
        f"{REDIRECT_URI}?st%61te=duplicate&{{query}}",
        f"{REDIRECT_URI}?extra=%ZZ&{{query}}",
        f"{REDIRECT_URI}?extra&{{query}}",
        f"{REDIRECT_URI}?{{query}}#unexpected",
        f"{REDIRECT_URI}?code={CODE}",
        f"{REDIRECT_URI}?code=&state=anything",
    ],
)
def test_rejects_malformed_callback(app: Flask, upstream: tuple, address: str) -> None:
    client = app.test_client()
    csrf, params = _start(client)
    _, mocked = upstream
    mocked.reset_mock()
    pasted = address.format(
        query=urlencode({"state": params["state"][0], "code": CODE})
    )
    html = _post(client, "callback", csrf, callback_url=pasted)
    assert "Paste the full Premier League sign-in address" in html
    assert pasted not in html
    mocked.assert_not_called()


def test_state_browser_cancel_and_replay(app: Flask, upstream: tuple) -> None:
    client = app.test_client()
    csrf = _csrf(_home(client))
    html = _post(client, "callback", csrf, callback_url=_callback("no-attempt"))
    assert "missing, expired or already used" in html

    csrf, params = _start(client)
    pasted = _callback(params["state"][0])
    assert "does not match" in _post(
        client, "callback", csrf, callback_url=_callback("wrong-state")
    )
    other = app.test_client()
    other_html = _home(other)
    assert AUTHORIZE not in other_html
    assert "missing, expired or already used" in _post(
        other, "callback", _csrf(other_html), callback_url=pasted
    )
    assert "cancelled" in _post(client, "cancel", csrf)
    assert "missing, expired or already used" in _post(
        client, "callback", csrf, callback_url=pasted
    )

    csrf, params = _start(client)
    pasted = _callback(params["state"][0])
    assert "Live squad verified" in _post(client, "callback", csrf, callback_url=pasted)
    assert "missing, expired or already used" in _post(
        client, "callback", csrf, callback_url=pasted
    )
    assert (
        sum(call.args == ("POST", TOKEN_URL) for call in upstream[1].call_args_list)
        == 1
    )


def test_expired_flow_can_restart(
    app: Flask, mongo: Collection, upstream: tuple
) -> None:
    client = app.test_client()
    csrf, params = _start(client)
    _post(client, "callback", csrf, callback_url=_callback(params["state"][0]))
    csrf, params = _start(client)
    mongo.update_one(
        {"_id": fpl_account.ACCOUNT_ID}, {"$set": {"pending.expires_at": 0}}
    )
    upstream[1].reset_mock()
    html = _post(client, "callback", csrf, callback_url=_callback(params["state"][0]))
    assert "missing, expired or already used" in html
    assert "<strong>Connected</strong>" in html
    assert "pending" not in mongo.find_one({"_id": fpl_account.ACCOUNT_ID})
    assert not any(call.args[0] == "POST" for call in upstream[1].call_args_list)
    _, replacement = _start(client)
    assert params["state"] != replacement["state"]


def test_disconnect_during_verification_does_not_restore_account(
    app: Flask, upstream: tuple
) -> None:
    client = app.test_client()
    csrf, params = _start(client)
    responses, _ = upstream
    team_response = responses[("GET", f"{fpl_account.FPL_API}/my-team/{ENTRY}/")]

    def disconnect_while_reading() -> dict:
        app.extensions["fpl_account"].disconnect()
        return {"picks": PICKS}

    team_response.json.side_effect = disconnect_while_reading
    html = _post(client, "callback", csrf, callback_url=_callback(params["state"][0]))
    assert "missing, expired or already used" in html
    assert "<strong>Disconnected</strong>" in html


def test_callback_cannot_be_replayed_during_exchange(
    app: Flask, mongo: Collection, upstream: tuple
) -> None:
    client = app.test_client()
    csrf, params = _start(client)
    with client.session_transaction(base_url=BASE_URL) as cookie:
        browser = cookie["fpl_browser"]
    pasted = _callback(params["state"][0])
    responses, mocked = upstream

    def replay_during_exchange() -> dict:
        pending = mongo.find_one({"_id": fpl_account.ACCOUNT_ID})["pending"]
        assert "verifier" not in pending
        assert "authorize_url" not in pending
        with pytest.raises(fpl_account.AccountError, match="already used"):
            app.extensions["fpl_account"].complete(browser, pasted)
        return MOCKED_RESPONSES[("POST", TOKEN_URL)]

    responses[("POST", TOKEN_URL)].json.side_effect = replay_during_exchange
    assert "Live squad verified" in _post(client, "callback", csrf, callback_url=pasted)
    assert sum(call.args == ("POST", TOKEN_URL) for call in mocked.call_args_list) == 1


@pytest.mark.parametrize(
    "phase,payload,status,message",
    [
        ("token", {}, 400, "Could not complete Premier League sign-in"),
        ("me", {"player": {"entry": None, "email": PROFILE}}, 200, "No FPL team"),
        ("me", {}, 403, "Could not verify the FPL account"),
        ("team", {}, 403, "Could not verify the live FPL squad"),
        (
            "team",
            {"picks": PICKS[:14] + PICKS[:1]},
            200,
            "Could not verify the live FPL squad",
        ),
        ("team", {"picks": PICKS}, 302, "Could not verify the live FPL squad"),
    ],
)
def test_failed_replacement_preserves_connection_and_hides_secrets(
    app: Flask,
    upstream: tuple,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture,
    phase: str,
    payload: dict,
    status: int,
    message: str,
) -> None:
    client = app.test_client()
    csrf, params = _start(client)
    _post(client, "callback", csrf, callback_url=_callback(params["state"][0]))
    responses, mocked = upstream
    target = {
        "token": ("POST", TOKEN_URL),
        "me": ("GET", f"{fpl_account.FPL_API}/me/"),
        "team": ("GET", f"{fpl_account.FPL_API}/my-team/{ENTRY}/"),
    }[phase]
    responses[target] = _reply(payload, status)
    if phase == "team":
        replacement_entry = ENTRY + 1
        responses[("GET", f"{fpl_account.FPL_API}/me/")] = _reply(
            {"player": {"entry": replacement_entry, "email": PROFILE}}
        )
        responses[("GET", f"{fpl_account.FPL_API}/my-team/{replacement_entry}/")] = (
            responses.pop(target)
        )
    csrf, params = _start(client)
    mocked.reset_mock()
    pasted = _callback(params["state"][0])
    html = _post(client, "callback", csrf, callback_url=pasted)
    assert message in html
    assert "<strong>Connected</strong>" in html
    if phase != "team":
        assert not any("/my-team/" in call.args[1] for call in mocked.call_args_list)
    captured = capsys.readouterr()
    for secret in (pasted, CODE, ACCESS, REFRESH, PROFILE, ID_TOKEN):
        assert all(secret not in text for text in (html, caplog.text, *captured))


@pytest.mark.parametrize("action", ["start", "callback", "cancel", "disconnect"])
def test_account_actions_require_post_and_csrf(app: Flask, action: str) -> None:
    client = app.test_client()
    csrf = _csrf(_home(client))
    url = f"/account/{action}"
    assert client.get(url, base_url=BASE_URL).status_code == 405
    for data in ({}, {"csrf": "wrong"}, {"csrf": [csrf, csrf]}):
        assert client.post(url, data=data, base_url=BASE_URL).status_code == 400


@pytest.mark.parametrize(
    "client_id,redirect_uri,secret,mongo_uri",
    [
        ("", REDIRECT_URI, "x" * 32, MONGO_URI),
        (CLIENT_ID, "", "x" * 32, MONGO_URI),
        (CLIENT_ID, "https://gaffer.test/a/login", "x" * 32, MONGO_URI),
        (CLIENT_ID, REDIRECT_URI, "fpl-gaffer-secret-key", MONGO_URI),
        (CLIENT_ID, REDIRECT_URI, "x" * 32, ""),
    ],
)
def test_disabled_config_keeps_public_ui(
    app: Flask,
    monkeypatch: pytest.MonkeyPatch,
    client_id: str,
    redirect_uri: str,
    secret: str,
    mongo_uri: str,
) -> None:
    monkeypatch.setenv("FPL_OIDC_CLIENT_ID", client_id)
    monkeypatch.setenv("FPL_OIDC_REDIRECT_URI", redirect_uri)
    monkeypatch.setenv("MONGODB_URI", mongo_uri)
    account_views.MongoClient.reset_mock()
    disabled = Flask("test-disabled-config")
    init_account(disabled, secret)
    account_views.MongoClient.assert_not_called()
    assert "fpl_account" not in disabled.extensions
    monkeypatch.delitem(app.extensions, "fpl_account")
    client = app.test_client()
    html = _home(client)
    assert "Account connection is not configured" in html
    assert "Run Analysis" in html
    assert "Report History" in html
    assert client.post("/account/start", base_url=BASE_URL).status_code == 404


def test_atlas_uri_selects_the_named_database_without_connecting(
    app: Flask, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "MONGODB_URI",
        "mongodb+srv://mongo.example.test/fplgaffer_test?authSource=admin",
    )
    monkeypatch.setattr(account_views, "MongoClient", MongoClient)
    configured = Flask("atlas-config")
    init_account(configured, app.secret_key)
    collection = configured.extensions["fpl_account"].collection
    try:
        assert collection.full_name == "fplgaffer_test.fpl_account"
        assert collection.write_concern.document == {"w": "majority"}
        assert collection.read_concern.level == "majority"
        assert configured.config["SESSION_COOKIE_SECURE"]
    finally:
        collection.database.client.close()


def test_uri_requires_a_database_without_echoing_credentials(
    app: Flask, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    uri = "mongodb://operator:synthetic-db-password@mongo.example.test/"
    monkeypatch.setenv("MONGODB_URI", uri)
    monkeypatch.setattr(account_views, "MongoClient", MongoClient)
    bad_config = Flask("missing-mongo-database")
    init_account(bad_config, app.secret_key)
    assert "fpl_account" not in bad_config.extensions
    monkeypatch.delitem(app.extensions, "fpl_account")
    monkeypatch.setitem(
        app.extensions,
        "fpl_account_config_error",
        bad_config.extensions["fpl_account_config_error"],
    )
    html = _home(app.test_client())
    assert "Check MONGODB_URI" in html
    assert "Public analysis is available" in html
    assert "synthetic-db-password" not in html + caplog.text


def test_mongo_write_failure_during_disconnect_does_not_claim_success(
    app: Flask,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = app.test_client()
    csrf, params = _start(client)
    _post(client, "callback", csrf, callback_url=_callback(params["state"][0]))
    collection = app.extensions["fpl_account"].collection
    unavailable = AutoReconnect(f"synthetic error containing {ACCESS}")
    monkeypatch.setattr(collection, "delete_one", Mock(side_effect=unavailable))
    html = _post(client, "disconnect", csrf)
    assert fpl_account.STORE_UNAVAILABLE in html
    assert "<strong>Connected</strong>" in html
    assert "FPL account disconnected" not in html
    assert ACCESS not in html + caplog.text


def test_public_analysis_and_history_with_connection(
    app: Flask, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, upstream: tuple
) -> None:
    ai = Mock(return_value="Synthetic AI recommendation")
    monkeypatch.setattr(web.settings, "ai_client", lambda: (True, object()))
    monkeypatch.setattr(ai_advisor, "ai_fpl_helper", ai)
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "GW_8_report.txt").write_text("Synthetic historical report")
    client = app.test_client()
    csrf, params = _start(client)
    _post(client, "callback", csrf, callback_url=_callback(params["state"][0]))
    _, mocked = upstream
    mocked.reset_mock()
    collection = app.extensions["fpl_account"].collection
    for mode in ("connected", "disconnected", "unavailable"):
        if mode == "disconnected":
            _post(client, "disconnect", csrf)
        elif mode == "unavailable":
            monkeypatch.setattr(
                collection, "find_one", Mock(side_effect=AutoReconnect(ACCESS))
            )
            home = _home(client)
            assert fpl_account.STORE_UNAVAILABLE in home
            assert ACCESS not in home
            assert "Run Analysis" in home
        response = client.post(
            "/analyze",
            data={"mode": "transfer", "source": "public", "num_replacements": 0},
            base_url=BASE_URL,
            follow_redirects=True,
        )
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert "No validated AI pick for the hypothetical replacements." in html
        assert "Synthetic AI recommendation" not in html
        assert not any(secret in html for secret in (ACCESS, REFRESH, PROFILE, CODE))
        assert all("my-team" not in call.args[1] for call in mocked.call_args_list)
        assert (
            "GET",
            f"{fpl_account.FPL_API}/entry/{PUBLIC_ENTRY}/event/8/picks/",
        ) in [call.args for call in mocked.call_args_list]
        assert not any(
            secret in ai.call_args.args[0]
            for secret in (ACCESS, REFRESH, PROFILE, CODE, str(ENTRY))
        )
    assert "Synthetic historical report" in client.get(
        "/report/GW_8_report.txt", base_url=BASE_URL
    ).get_data(as_text=True)


ROTATED_ACCESS = "synthetic-rotated-access"
ROTATED_REFRESH = "synthetic-rotated-refresh"
ROTATED = {
    "access_token": ROTATED_ACCESS,
    "refresh_token": ROTATED_REFRESH,
    "expires_in": 3600,
    "id_token": ID_TOKEN,
}
LIVE_CALL = ("GET", f"{fpl_account.FPL_API}/my-team/{ENTRY}/")
REFRESH_CALL = ("POST", TOKEN_URL)


@pytest.fixture
def signed_in(app: Flask, upstream: tuple) -> tuple:
    client = app.test_client()
    csrf, params = _start(client)
    _post(client, "callback", csrf, callback_url=_callback(params["state"][0]))
    responses, mocked = upstream
    responses[REFRESH_CALL] = _reply(ROTATED)
    mocked.reset_mock()
    return client, app.extensions["fpl_account"], responses, mocked


def _set_connection(mongo: Collection, **fields: Any) -> None:
    mongo.update_one(
        {"_id": fpl_account.ACCOUNT_ID},
        {"$set": {f"connection.{field}": value for field, value in fields.items()}},
    )


def _connection(mongo: Collection) -> dict:
    return mongo.find_one({"_id": fpl_account.ACCOUNT_ID})["connection"]


@pytest.mark.parametrize("seconds_left", [-60, 60, 3600])
def test_refresh_window_rotation_and_restart(
    signed_in: tuple, mongo: Collection, seconds_left: int
) -> None:
    client, account, _, mocked = signed_in
    _set_connection(mongo, expires_at=time.time() + seconds_left)
    due = seconds_left <= fpl_account.REFRESH_AHEAD
    assert ("<strong>Expiring soon</strong>" in _home(client)) is due
    mocked.assert_not_called()
    snapshot = account.live_snapshot()
    if due:
        renewal, live = mocked.call_args_list
        assert renewal.args == REFRESH_CALL
        assert renewal.kwargs["allow_redirects"] is False
        assert renewal.kwargs["data"] == {
            "grant_type": "refresh_token",
            "client_id": CLIENT_ID,
            "refresh_token": REFRESH,
        }
        assert live.kwargs["headers"]["x-api-authorization"] == (
            f"Bearer {ROTATED_ACCESS}"
        )
    else:
        assert [call.args for call in mocked.call_args_list] == [LIVE_CALL]
    saved = _connection(mongo)
    assert "renewal" not in saved and "id_token" not in saved
    assert saved["last_synced"] == snapshot.fetched_at
    assert saved["refresh_token"] == (ROTATED_REFRESH if due else REFRESH)
    restarted = fpl_account.FPLAccount(CLIENT_ID, REDIRECT_URI, mongo)
    mocked.reset_mock()
    restarted.live_snapshot()
    assert [call.args for call in mocked.call_args_list] == [LIVE_CALL]
    assert "<strong>Connected</strong>" in _home(client)


def test_legacy_connection_uses_discovery_and_preserves_omitted_refresh_token(
    signed_in: tuple, mongo: Collection
) -> None:
    _, account, responses, mocked = signed_in
    mongo.update_one(
        {"_id": fpl_account.ACCOUNT_ID},
        {
            "$unset": {
                "connection.token_endpoint": "",
                "connection.generation": "",
                "connection.redirect_uri": "",
            },
            "$set": {"connection.expires_at": 1},
        },
    )
    responses[REFRESH_CALL] = _reply({"access_token": ROTATED_ACCESS})
    account.live_snapshot()
    assert [call.args for call in mocked.call_args_list] == [
        ("GET", fpl_account.DISCOVERY_URL),
        REFRESH_CALL,
        LIVE_CALL,
    ]
    assert _connection(mongo)["refresh_token"] == REFRESH
    assert _connection(mongo)["expires_at"] is None


@pytest.mark.parametrize(
    "denial_status,retry_status", [(401, 200), (401, 401), (403, 200)]
)
def test_rejected_bearer_refreshes_and_retries_once(
    signed_in: tuple, mongo: Collection, denial_status: int, retry_status: int
) -> None:
    client, account, responses, mocked = signed_in
    _set_connection(mongo, expires_at=None)
    previous_sync = _connection(mongo)["last_synced"]
    original_response = responses[LIVE_CALL]

    def reject_then_read(method: str, url: str, **kwargs: Any) -> Mock:
        if (method, url) == LIVE_CALL:
            if kwargs["headers"]["x-api-authorization"] == f"Bearer {ACCESS}":
                denied = _reply(status=denial_status)
                denied.headers = {
                    "WWW-Authenticate": 'Bearer realm="FPL", error="invalid_token"'
                }
                return denied
            assert _connection(mongo)["access_token"] == ROTATED_ACCESS
            if retry_status == 200:
                return original_response
            return _reply(status=retry_status)
        return responses[method, url]

    mocked.side_effect = reject_then_read
    if retry_status == 200:
        assert account.live_snapshot().fetched_at > previous_sync
    else:
        with pytest.raises(fpl_account.AccountAccessError, match="Reconnect"):
            account.live_snapshot()
        assert _connection(mongo)["last_synced"] == previous_sync
        assert "<strong>Reconnect needed</strong>" in _home(client)
    assert [call.args for call in mocked.call_args_list] == [
        LIVE_CALL,
        REFRESH_CALL,
        LIVE_CALL,
    ]


def test_generic_forbidden_response_does_not_refresh(signed_in: tuple) -> None:
    client, account, responses, mocked = signed_in
    forbidden = _reply(status=403)
    forbidden.headers = {}
    responses[LIVE_CALL] = forbidden
    with pytest.raises(fpl_account.AccountError, match="Could not read the live"):
        account.live_snapshot()
    assert [call.args for call in mocked.call_args_list] == [LIVE_CALL]
    assert "<strong>Connected</strong>" in _home(client)


def test_sign_in_without_refresh_token_works_until_access_expires(
    app: Flask, mongo: Collection, upstream: tuple
) -> None:
    client = app.test_client()
    csrf, params = _start(client)
    responses, mocked = upstream
    responses[REFRESH_CALL] = _reply({"access_token": ACCESS, "expires_in": 60})
    html = _post(client, "callback", csrf, callback_url=_callback(params["state"][0]))
    assert "<strong>Expiring soon</strong>" in html
    assert "PL did not provide a refresh token" in html
    account = app.extensions["fpl_account"]
    mocked.reset_mock()
    account.live_snapshot()
    assert [call.args for call in mocked.call_args_list] == [LIVE_CALL]
    _set_connection(mongo, expires_at=1)
    mocked.reset_mock()
    assert "<strong>Reconnect needed</strong>" in _home(client)
    with pytest.raises(
        fpl_account.AccountAccessError, match="Saved FPL access expired"
    ):
        account.live_snapshot()
    mocked.assert_not_called()


def test_renewal_timeout_is_retryable(signed_in: tuple, mongo: Collection) -> None:
    _, account, responses, mocked = signed_in
    _set_connection(mongo, expires_at=1)
    original = mocked.side_effect
    mocked.side_effect = requests.Timeout(REFRESH)
    with pytest.raises(fpl_account.AccountError, match="Could not renew FPL access"):
        account.live_snapshot()
    assert "renewal" not in _connection(mongo)
    mocked.side_effect = original
    responses[REFRESH_CALL] = _reply(ROTATED)
    assert account.live_snapshot().entry_id == ENTRY


@pytest.mark.parametrize(
    "status,error",
    [(400, "invalid_grant"), (400, "unsupported_grant_type"), (503, "unavailable")],
)
def test_renewal_failure_preserves_sync_and_public_mode(
    signed_in: tuple,
    mongo: Collection,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    error: str,
) -> None:
    client, _, responses, mocked = signed_in
    ai = Mock(return_value="Synthetic AI recommendation")
    monkeypatch.setattr(web.settings, "ai_client", lambda: (True, object()))
    monkeypatch.setattr(ai_advisor, "ai_fpl_helper", ai)
    _set_connection(mongo, expires_at=1)
    saved = _connection(mongo)
    responses[REFRESH_CALL] = _reply(
        {"error": error, "error_description": f"{REFRESH} {PROFILE}"}, status
    )
    response = client.post(
        "/analyze", data={"source": "live", "num_replacements": 0}, base_url=BASE_URL
    )
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Run with public snapshot" in html and 'value="public" selected' in html
    assert not any(private in html for private in (REFRESH, ACCESS, PROFILE))
    assert [call.args for call in mocked.call_args_list].count(REFRESH_CALL) == 1
    assert LIVE_CALL not in [call.args for call in mocked.call_args_list]
    assert _connection(mongo)["last_synced"] == saved["last_synced"]
    assert "renewal" not in _connection(mongo)
    ai.assert_not_called()
    public = client.post(
        "/analyze",
        data={"source": "public", "num_replacements": 0},
        base_url=BASE_URL,
        follow_redirects=True,
    )
    assert "Public Team ID (deadline picks)" in public.get_data(as_text=True)
    if status == 400:
        assert "<strong>Reconnect needed</strong>" in html
        assert "refresh_token" not in _connection(mongo)
        csrf, params = _start(client)
        responses[REFRESH_CALL] = _reply(MOCKED_RESPONSES[REFRESH_CALL])
        html = _post(
            client, "callback", csrf, callback_url=_callback(params["state"][0])
        )
        assert "<strong>Connected</strong>" in html
    else:
        assert "<strong>Expiring soon</strong>" in html
        assert _connection(mongo) == saved
        responses[REFRESH_CALL] = _reply(ROTATED)
        live = client.post(
            "/analyze",
            data={"source": "live", "num_replacements": 0},
            base_url=BASE_URL,
            follow_redirects=True,
        )
        assert "Live account (editable squad)" in live.get_data(as_text=True)


def test_concurrent_scheduler_and_analysis_share_one_exchange(
    signed_in: tuple, mongo: Collection, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, scheduler, responses, mocked = signed_in
    _set_connection(mongo, expires_at=1)
    worker = fpl_account.FPLAccount(CLIENT_ID, REDIRECT_URI, mongo)
    exchanging, waiting = Event(), Event()
    read = worker._read_connection

    def observe_claim() -> dict:
        connection = read()
        if connection.get("renewal"):
            waiting.set()
        return connection

    def rotate() -> dict:
        exchanging.set()
        assert waiting.wait(5)
        return ROTATED

    monkeypatch.setattr(worker, "_read_connection", observe_claim)
    responses[REFRESH_CALL].json.side_effect = rotate
    with ThreadPoolExecutor(max_workers=2) as pool:
        renewal = pool.submit(scheduler.renew_if_due)
        assert exchanging.wait(5)
        live = pool.submit(worker.live_snapshot)
        assert renewal.result(timeout=5) == "FPL access renewed."
        assert live.result(timeout=5).entry_id == ENTRY
    assert [call.args for call in mocked.call_args_list] == [REFRESH_CALL, LIVE_CALL]
    assert mocked.call_args.kwargs["headers"] == {
        "x-api-authorization": f"Bearer {ROTATED_ACCESS}"
    }


@pytest.mark.parametrize("action", ["disconnect", "replace"])
def test_disconnect_or_replacement_during_rotation_wins(
    signed_in: tuple, mongo: Collection, action: str
) -> None:
    _, account, responses, mocked = signed_in
    _set_connection(mongo, expires_at=1)
    replacement = {"access_token": "new-sign-in-access", "expires_in": 3600}

    def change_connection(method: str, url: str, **kwargs: Any) -> Mock:
        if (method, url) == REFRESH_CALL:
            if kwargs["data"]["grant_type"] == "authorization_code":
                return _reply(replacement)
            if action == "disconnect":
                account.disconnect()
            else:
                browser = "replacement-browser"
                account.start(browser)
                pending = mongo.find_one({"_id": fpl_account.ACCOUNT_ID})["pending"]
                account.complete(browser, _callback(pending["state"]))
            return _reply(ROTATED)
        return responses[method, url]

    mocked.side_effect = change_connection
    with pytest.raises(fpl_account.AccountAccessError, match="connection changed"):
        account.live_snapshot()
    if action == "disconnect":
        assert mongo.count_documents({}) == 0
    else:
        saved = _connection(mongo)
        assert saved["access_token"] == replacement["access_token"]
        assert "renewal" not in saved
        assert "refresh_token" not in saved


def test_failed_rotation_commit_never_uses_unpersisted_access(
    signed_in: tuple, mongo: Collection, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, account, _, mocked = signed_in
    _set_connection(mongo, expires_at=1)
    update_one = mongo.update_one

    def fail_commit(match: dict, update: dict, **kwargs: Any) -> Any:
        if "connection.revision" in update.get("$set", {}):
            raise AutoReconnect(ROTATED_ACCESS)
        return update_one(match, update, **kwargs)

    monkeypatch.setattr(mongo, "update_one", fail_commit)
    with pytest.raises(fpl_account.AccountAccessError, match="could not be confirmed"):
        account.live_snapshot()
    assert [call.args for call in mocked.call_args_list] == [REFRESH_CALL]
    assert _connection(mongo)["access_token"] == ACCESS
    stale = {"$set": {"connection.renewal.started_at": 1}}
    update_one({"_id": fpl_account.ACCOUNT_ID}, stale)
    with pytest.raises(fpl_account.AccountAccessError, match="could not be confirmed"):
        account.live_snapshot()
    assert [call.args for call in mocked.call_args_list] == [REFRESH_CALL]
    assert "<strong>Reconnect needed</strong>" in _home(client)


def test_scheduler_is_opt_in_and_does_not_fetch_picks(
    signed_in: tuple,
    mongo: Collection,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    _, _, _, mocked = signed_in
    monkeypatch.setenv("FPL_SCHEDULED_RENEWAL", "0")
    assert renew_fpl.main() == 0
    mocked.assert_not_called()
    monkeypatch.setenv("FPL_SCHEDULED_RENEWAL", "1")
    assert renew_fpl.main() == 0
    mocked.assert_not_called()
    saved = _connection(mongo)
    _set_connection(mongo, expires_at=1)
    assert renew_fpl.main() == 0
    assert [call.args for call in mocked.call_args_list] == [REFRESH_CALL]
    assert _connection(mongo)["last_synced"] == saved["last_synced"]
    output = capsys.readouterr()
    assert "FPL access renewed." in output.out
    assert not any(value in output.out for value in (ACCESS, REFRESH, ROTATED_ACCESS))
