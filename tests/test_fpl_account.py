import base64
import hashlib
import re
from html import unescape
from pathlib import Path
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
from config import account_views, fpl_account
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
    assert f"Entry ID {ENTRY}" in html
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
    for secret in (CODE, ACCESS, REFRESH, PROFILE, ID_TOKEN, verifier):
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
    assert restarted.status("fresh-browser")["entry_id"] == ENTRY

    html = _post(client, "disconnect", csrf)
    assert "Connect FPL Account" in html
    assert f"Entry ID {ENTRY}" not in html
    assert restarted.status("fresh-browser")["entry_id"] is None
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
    assert f"Entry ID {ENTRY}" in html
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
    assert f"Entry ID {ENTRY}" not in html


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
    assert f"Entry ID {ENTRY}" in html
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
    assert f"Entry ID {ENTRY}" in html
    assert "FPL account disconnected" not in html
    assert ACCESS not in html + caplog.text


def test_public_analysis_and_history_with_connection(
    app: Flask, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, upstream: tuple
) -> None:
    ai = Mock(return_value="Synthetic AI recommendation")
    monkeypatch.setattr(web.settings, "ai_client", lambda: (True, object()))
    monkeypatch.setattr(web.ai_advisor, "ai_fpl_helper", ai)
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
        assert "Synthetic AI recommendation" in html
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
