import json
import re
import time
from copy import deepcopy
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import mongomock
import pytest
import requests
from flask.testing import FlaskClient

import web
from config.fpl_account import ACCOUNT_ID, FPL_API, FPLAccount
from models.squad_snapshot import SquadSnapshot, format_sync_time

LIVE_ENTRY = 910001
PUBLIC_ENTRY = 910002
OTHER_ENTRY = 910003
ACCESS = "mock-squad-access"
PRIVATE_MARKER = "mock-private-player-profile"
SYNCED = 1750000000.0
LIVE_URL = f"{FPL_API}/my-team/{LIVE_ENTRY}/"
BOOTSTRAP = {
    "events": [{"id": 8, "is_current": True}, {"id": 9, "is_next": True}],
    "teams": [
        {"id": team, "short_name": f"T{team}", "strength": 3} for team in range(1, 9)
    ],
    "elements": [
        {
            "id": player,
            "web_name": f"Fixture P{player:02}",
            "element_type": {1: 2, 5: 3, 16: 2, 17: 2, 21: 2}.get(
                player, (player - 1) % 4 + 1
            ),
            "team": (player - 1) % 8 + 1,
            "now_cost": {17: 53, 21: 52}.get(player, 50 if player <= 16 else 65),
            "minutes": player * 30,
            "total_points": player * 2,
            "status": "i" if player in (1, 16) else "a",
        }
        for player in range(1, 33)
    ],
}
LIVE_PICKS = {
    "picks": [
        {
            "element": player,
            "position": player - 1,
            "is_captain": player == 2,
            "is_vice_captain": player == 3,
            "multiplier": 2 if player == 2 else int(player <= 12),
            "purchase_price": 44,
            "selling_price": 45,
        }
        for player in range(2, 17)
    ],
    "transfers": {"bank": 7, "value": 900, "limit": 2, "made": 0, "cost": 0},
    "chips": [
        {
            "name": "wildcard",
            "number": 2,
            "status_for_entry": "available",
            "start_event": 1,
            "stop_event": 19,
            "played_by_entry": [],
        }
    ],
    "profile": PRIVATE_MARKER,
}


def public_url(entry: int) -> str:
    return f"{FPL_API}/entry/{entry}/event/8/picks/"


def public_picks(first_player: int, bank: int) -> dict:
    return {
        "picks": [
            {"element": player} for player in range(first_player, first_player + 15)
        ],
        "entry_history": {"event": 8, "bank": bank, "event_transfers": 1},
        "active_chip": "bboost",
    }


def fake_upstream(method: str, url: str, **kwargs: Any) -> Mock:
    """Provide only the expected read endpoints using synthetic FPL data."""
    assert method == "GET"
    responses = {
        web.constants.BOOTSTRAP_URL: BOOTSTRAP,
        web.constants.FIXTURE_URL: [],
        LIVE_URL: LIVE_PICKS,
        public_url(PUBLIC_ENTRY): public_picks(1, 11),
        public_url(OTHER_ENTRY): public_picks(2, 0),
    }
    response = Mock(status_code=200)
    response.json.return_value = deepcopy(responses[url])
    return response


def connected_account() -> FPLAccount:
    """Create a mock Phase 1 connection ready for analysis."""
    collection = mongomock.MongoClient().test.fpl_account
    collection.insert_one(
        {
            "_id": ACCOUNT_ID,
            "connection": {
                "entry_id": LIVE_ENTRY,
                "client_id": "test-client",
                "access_token": ACCESS,
                "expires_at": time.time() + 3600,
                "last_synced": SYNCED,
            },
        }
    )
    return FPLAccount(
        "test-client", "https://fantasy.premierleague.com/a/login", collection
    )


@pytest.fixture
def analysis(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple:
    upstream = Mock(side_effect=fake_upstream)
    ai = Mock(return_value="Mocked AI notes")
    account = connected_account()
    monkeypatch.setattr(requests, "request", upstream)
    monkeypatch.setattr(requests, "get", lambda url, **kw: upstream("GET", url, **kw))
    monkeypatch.setattr(web.settings, "ai_client", lambda: (True, object()))
    monkeypatch.setattr(web.ai_advisor, "ai_fpl_helper", ai)
    monkeypatch.setattr(web, "_nav_deadline_cache", {"timestamp": 0, "data": {}})
    monkeypatch.setattr(web.constants, "TEAM_ID", str(PUBLIC_ENTRY))
    monkeypatch.setitem(web.app.config, "TESTING", True)
    monkeypatch.setitem(web.app.extensions, "fpl_account", account)
    monkeypatch.chdir(tmp_path)
    return web.app.test_client(), upstream, ai, account


def run_report(client: FlaskClient, **fields: Any) -> str:
    response = client.post("/analyze", data=fields, follow_redirects=True)
    assert response.request.path.startswith("/report/")
    assert response.headers["Cache-Control"] == "no-store"
    return response.get_data(as_text=True)


def test_live_uses_verified_entry_and_sale_price(
    analysis: tuple, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    client, upstream, ai, account = analysis
    home = client.get("/").get_data(as_text=True)
    assert 'value="live" selected' in home
    assert "Last synced: " + format_sync_time(SYNCED) in home
    assert all(
        call.args[1] == web.constants.BOOTSTRAP_URL for call in upstream.call_args_list
    )
    upstream.reset_mock()

    live = run_report(client, source="live", team_id=OTHER_ENTRY, num_replacements=15)
    details = live.split('<div class="alert alert-info">', 1)[1].split("</div>", 1)[0]
    assert re.findall(r"<li>(.*?)</li>", details) == [
        "Target gameweek: GW 9",
        "Source: Live account (editable squad)",
        "Bank: £0.7m",
        "Free Transfers: Unknown",
    ]
    assert "Fixture P16" in live
    assert "Lineup recommendation" in live and "<caption>Starting XI</caption>" in live
    assert "Fixture P01" not in live
    assert "Fixture P21" in live  # Costs 52, exactly bank (7) plus sale price (45).
    assert "Fixture P17" not in live  # Costs 53, below bank plus market price (57).
    assert re.search(
        r"Top Recommendations:</strong>\s*<pre[^>]*>"
        r"1\. Fixture P21 - £0\.7m more \(Rating: [\d.]+\)",
        live,
    )
    assert [call.args[1] for call in upstream.call_args_list] == [
        web.constants.BOOTSTRAP_URL,
        LIVE_URL,
        web.constants.FIXTURE_URL,
    ]
    assert upstream.call_args_list[1].kwargs["headers"] == {
        "x-api-authorization": f"Bearer {ACCESS}"
    }
    assert account.status("mock-browser")["last_synced"] > SYNCED
    ai.assert_not_called()
    with client.session_transaction() as cookie:
        assert set(cookie) == {"fpl_browser", "fpl_csrf", "current_report"}
    report = (tmp_path / "reports" / "GW_9_report.txt").read_text()
    assert "1. Fixture P21 - £0.7m more (Rating:" in report
    reopened = client.get("/report/GW_9_report.txt").text
    assert "1. Fixture P21 - £0.7m more (Rating:" in reopened
    captured = capsys.readouterr()
    for private in (str(LIVE_ENTRY), ACCESS, PRIVATE_MARKER):
        assert all(
            private not in text for text in (live, report, str(cookie), *captured)
        )
    assert "Bank: £0.7m" not in captured.out


def test_explicit_and_configured_public_entries_are_request_local(
    analysis: tuple,
) -> None:
    client, upstream, ai, _ = analysis
    other = run_report(client, source="public", team_id=OTHER_ENTRY, num_replacements=0)
    configured = run_report(client, source="public", num_replacements=15)
    assert "Fixture P16" in other and "Fixture P01" not in other
    assert "Bank: £0.0m" in other
    assert "Fixture P01" in configured and "Fixture P16" not in configured
    assert "Bank: £1.1m" in configured
    assert "Fixture P17" in configured
    assert "Public Team ID (deadline picks)" in configured
    assert "market-price estimates" in configured
    assert "Hypothetical individual replacements only" in configured
    assert "Public picks cannot confirm free transfers or sale prices." in configured
    assert "FT-1-" not in configured
    assert "Snapshot gameweek: GW 8" in configured
    assert "Target gameweek: GW 9" in configured
    assert "<caption>Bench</caption>" in configured
    assert [
        call.args[1]
        for call in upstream.call_args_list
        if call.args[1] not in {web.constants.BOOTSTRAP_URL, web.constants.FIXTURE_URL}
    ] == [public_url(OTHER_ENTRY), public_url(PUBLIC_ENTRY)]
    assert ai.call_count == 2
    for call, count in zip(ai.call_args_list, (0, 11)):
        payload = call.args[0]
        decoded = json.loads(payload)
        assert "bank" not in decoded
        assert decoded["transfer_pool_size"] == count
        assert "Fixture P01" not in decoded["options"]  # An injured bench defender.
        assert all(
            str(entry) not in payload
            for entry in (LIVE_ENTRY, PUBLIC_ENTRY, OTHER_ENTRY)
        )


def test_normalizes_optional_fields_without_assuming_transfer_allowance() -> None:
    live = SquadSnapshot.from_fpl(LIVE_PICKS, "live", LIVE_ENTRY, SYNCED)
    assert live.player_ids == tuple(range(2, 17))
    assert live.entry_id == LIVE_ENTRY
    assert live.gameweek is None
    assert live.squad_value == 900
    assert live.picks[0].position == 1 and live.picks[0].is_captain
    assert live.picks[0].multiplier == 2 and live.picks[-1].multiplier == 0
    assert live.picks[0].purchase_price == 44 and live.picks[0].selling_price == 45
    assert live.transfers.limit == 2 and live.transfers.made == 0
    assert live.chips[0].status_for_entry == "available"
    assert live.chips[0].played_by_entry == ()

    public = SquadSnapshot.from_fpl(
        public_picks(1, 0), "public", PUBLIC_ENTRY, SYNCED, 8
    )
    assert public.bank == 0 and public.gameweek == 8
    assert public.chips is None and public.active_chip == "bboost"
    assert public.transfers.limit is None and public.transfers.made == 1
    assert public.picks[0].selling_price is None and public.picks[0].position is None


@pytest.mark.parametrize("source", ["live", "public"])
def test_missing_bank_does_not_assume_zero(analysis: tuple, source: str) -> None:
    client, upstream, _, _ = analysis
    data = {"picks": LIVE_PICKS["picks"]}
    url = LIVE_URL if source == "live" else public_url(PUBLIC_ENTRY)
    upstream.side_effect = lambda method, address, **kw: (
        Mock(status_code=200, **{"json.return_value": data})
        if address == url
        else fake_upstream(method, address, **kw)
    )
    report = run_report(client, source=source)
    assert "Bank: Unknown" in report
    assert "Bank unavailable; affordability not checked." in report
    snapshot = SquadSnapshot.from_fpl(data, source, LIVE_ENTRY, SYNCED)
    assert snapshot.transfers.limit is None and snapshot.transfers.made is None


def test_missing_live_sale_price_does_not_use_market_price(analysis: tuple) -> None:
    client, upstream, _, _ = analysis
    data = deepcopy(LIVE_PICKS)
    for pick in data["picks"]:
        pick.pop("selling_price")
    upstream.side_effect = lambda method, url, **kw: (
        Mock(status_code=200, **{"json.return_value": data})
        if url == LIVE_URL
        else fake_upstream(method, url, **kw)
    )
    report = run_report(client, source="live", num_replacements=15)
    assert "Bank: £0.7m" in report
    assert "Sale price unavailable; affordability not checked." in report
    assert "Fixture P17" not in report and "Fixture P21" not in report
    assert "Top Recommendations:" not in report


@pytest.mark.parametrize(
    "failure,message",
    [
        ("expired", "Saved FPL access expired"),
        ("denied", "FPL rejected the saved connection"),
        ("timeout", "Could not read the live FPL squad"),
        ("bad picks", "Could not read the live FPL squad"),
    ],
)
def test_failed_live_run_preserves_sync_and_offers_explicit_public_run(
    analysis: tuple, tmp_path: Path, failure: str, message: str
) -> None:
    client, upstream, ai, account = analysis

    def failing_upstream(method: str, url: str, **kw: Any) -> Mock:
        if url != LIVE_URL:
            return fake_upstream(method, url, **kw)
        if failure == "denied":
            return Mock(status_code=401)
        if failure == "timeout":
            raise requests.Timeout(ACCESS)
        return Mock(status_code=200, **{"json.return_value": {"picks": []}})

    upstream.side_effect = failing_upstream
    if failure == "expired":
        account.collection.update_one(
            {"_id": ACCOUNT_ID}, {"$set": {"connection.expires_at": 1}}
        )
    response = client.post(
        "/analyze",
        data={"source": "live", "team_id": OTHER_ENTRY, "num_replacements": 2},
    )
    html = response.get_data(as_text=True)
    assert response.status_code == 200 and message in html
    assert "Reconnect" in html and "Run with public snapshot" in html
    assert 'value="public" selected' in html and f'value="{OTHER_ENTRY}"' in html
    assert "Last synced: " + format_sync_time(SYNCED) in html
    urls = [call.args[1] for call in upstream.call_args_list]
    assert all("/entry/" not in url for url in urls)
    assert (LIVE_URL in urls) is (failure != "expired")
    assert ACCESS not in html and not (tmp_path / "reports").exists()
    ai.assert_not_called()
    public = run_report(client, source="public", team_id=OTHER_ENTRY)
    assert "Source: Public Team ID (deadline picks)" in public
    assert account.status("mock-browser")["last_synced"] == SYNCED


def test_manual_wildcard_without_entry_or_account(
    analysis: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, upstream, ai, _ = analysis
    monkeypatch.delitem(web.app.extensions, "fpl_account")
    monkeypatch.setattr(web.constants, "TEAM_ID", "")
    report = run_report(client, mode="wildcard", source="live", team_cost=99.5)
    assert "Source: Manual Wildcard budget (no squad snapshot)" in report
    assert "Target gameweek: GW 9" in report
    assert "Squad:" in report and "Mocked AI notes" in report
    assert json.loads(ai.call_args.args[0])["budget_limit"] == 99.5
    assert {call.args[1] for call in upstream.call_args_list} == {
        web.constants.BOOTSTRAP_URL,
        web.constants.FIXTURE_URL,
    }
    assert client.get("/results").headers["Location"] == "/report/Wildcard_report.txt"


def test_lineup_with_ai_disabled_and_history(
    analysis: tuple, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, _, ai, _ = analysis
    monkeypatch.setattr(web.settings, "ai_client", lambda: (False, None))
    html = run_report(client, source="public")
    for caption, count in (("Starting XI", 11), ("Bench", 4)):
        table = html.split(f"<caption>{caption}</caption>", 1)[1].split("</table>")[0]
        assert table.split("<tbody>")[1].count("<tr>") == count
    assert "<td>Captain</td>" in html and "<td>Vice-captain</td>" in html
    assert "Public Team ID (deadline picks)" in html and "GW 9 · XI projection" in html
    assert "AI Model: disabled (no API key)" in html
    file = tmp_path / "reports" / "GW_8_report.txt"
    file.write_text(
        "TRANSFER MODE\nFPL TEAM ASSESSMENT\n"
        "| Name | Pos |\n| Old | DEF |\nAI Response\n"
    )
    history = client.get("/report/GW_8_report.txt").get_data(as_text=True)
    assert "<td>Old</td>" in history and "Lineup recommendation" not in history
    assert ai.call_args.args[2:] == (None, False)


def test_only_displayed_starters_are_in_public_transfer_payload(
    analysis: tuple,
) -> None:
    client, _, ai, _ = analysis
    html = run_report(client, source="public", num_replacements=15)
    starting_xi = html.split("<caption>Starting XI</caption>")[1].split("</table>")[0]
    baseline_names = set(re.findall(r"Fixture P\d+", starting_xi))
    payload = json.loads(ai.call_args.args[0])
    assert len(baseline_names) == 11
    assert set(payload["options"]) == baseline_names
    assert all(
        p["id"] not in range(1, 16)
        for option in payload["options"].values()
        for p in option["candidates"]
    )


def test_invalid_player_data_disables_lineup_and_replacements(analysis: tuple) -> None:
    client, upstream, ai, _ = analysis
    bootstrap = deepcopy(BOOTSTRAP)
    bootstrap["elements"] = bootstrap["elements"][1:]
    upstream.side_effect = lambda method, url, **kw: (
        Mock(status_code=200, **{"json.return_value": bootstrap})
        if url == web.constants.BOOTSTRAP_URL
        else fake_upstream(method, url, **kw)
    )
    html = run_report(client, source="public", num_replacements=11)
    assert "Lineup unavailable: The squad could not be matched" in html
    assert "Starting XI" not in html and "Replace:" not in html
    ai.assert_not_called()


def test_incomplete_public_payload_explains_unavailable_lineup(analysis: tuple) -> None:
    client, upstream, ai, _ = analysis
    upstream.side_effect = lambda method, url, **kw: (
        Mock(status_code=200, **{"json.return_value": {"picks": [{"element": 1}]}})
        if url == public_url(PUBLIC_ENTRY)
        else fake_upstream(method, url, **kw)
    )
    response = client.post("/analyze", data={"source": "public"}, follow_redirects=True)
    assert response.request.path == "/"
    assert "Lineup unavailable: FPL returned incomplete or invalid public picks." in (
        response.get_data(as_text=True)
    )
    ai.assert_not_called()
