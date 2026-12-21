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
from pulp import PulpSolverError

import web
from ai import ai_advisor
from config.fpl_account import ACCOUNT_ID, FPL_API, FPLAccount
from models import lineup, ratings, wildcard_optimizer
from models.squad_snapshot import SquadSnapshot, format_sync_time
from utils.report_view import parse_report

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
    monkeypatch.setattr(ai_advisor, "ai_fpl_helper", ai)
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
    my_team_table = live.split("👥 My Team", 1)[1].split("</table>", 1)[0]
    headers = re.findall(r"<th>(.*?)</th>", my_team_table)
    for caption, size in (("Starting XI", 11), ("Bench", 4)):
        after_caption = live.split(f"<caption>{caption}</caption>", 1)[1]
        table = after_caption.split("</table>", 1)[0]
        assert re.findall(r"<th>(.*?)</th>", table) == headers
        rows = re.findall(r"<tr>\s*(<td>.*?)</tr>", table, re.S)
        assert len(rows) == size
        assert all(len(re.findall(r"<td>", row)) == len(headers) for row in rows)
    assert re.search(r"<td>Fixture P\d+ \(Captain\)</td>", live)
    assert re.search(
        r"<td>Fixture P16 \(Outfield sub \d\)</td>\s*<td>T8</td>",
        live,
    )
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
    assert "Replace:" not in other
    assert "Fixture P01" in configured and "Fixture P16" not in configured
    assert "Fixture P17" in configured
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


@pytest.mark.parametrize("picks_status", [200, 404, 503])
def test_public_picks_during_deadline_rollover(
    analysis: tuple, picks_status: int
) -> None:
    client, upstream, _, _ = analysis
    data = deepcopy(BOOTSTRAP)
    now = int(time.time())
    data["events"][1]["deadline_time_epoch"] = now - 60
    data["events"].append({"id": 10, "deadline_time_epoch": now + 600})
    new_picks_url = f"{FPL_API}/entry/{PUBLIC_ENTRY}/event/9/picks/"

    def upstream_response(method: str, url: str, **kw: Any) -> Mock:
        if url == web.constants.BOOTSTRAP_URL:
            return Mock(status_code=200, **{"json.return_value": data})
        if url == new_picks_url:
            response = requests.Response()
            response.status_code = picks_status
            picks = public_picks(1, 11)
            picks["entry_history"]["event"] = 9
            return Mock(
                status_code=picks_status,
                raise_for_status=response.raise_for_status,
                **{"json.return_value": picks},
            )
        return fake_upstream(method, url, **kw)

    upstream.side_effect = upstream_response
    response = client.post("/analyze", data={"source": "public"}, follow_redirects=True)
    urls = [
        call.args[1] for call in upstream.call_args_list if "/entry/" in call.args[1]
    ]
    if picks_status == 503:
        assert response.request.path == "/"
        assert "Could not read public deadline picks." in response.text
        assert urls == [new_picks_url]
    else:
        assert response.request.path == "/report/GW_10_report.txt"
        assert "Target gameweek: GW 10" in response.text
        if picks_status == 404:
            assert "Snapshot gameweek: GW 8" in response.text
            assert urls == [new_picks_url, public_url(PUBLIC_ENTRY)]
        else:
            assert "Snapshot gameweek: GW 9" in response.text
            assert urls == [new_picks_url]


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
    assert ("Bank: Unknown" in report) == (source == "live")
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


@pytest.mark.parametrize("source", ["live", "public"])
def test_owned_starter_without_market_price_stays_in_weekly_report(
    analysis: tuple, tmp_path: Path, source: str
) -> None:
    client, upstream, _, _ = analysis
    data = deepcopy(BOOTSTRAP)
    data["elements"][1]["now_cost"] = 0  # P02, a projected starting defender.
    upstream.side_effect = lambda method, url, **kw: (
        Mock(status_code=200, **{"json.return_value": data})
        if url == web.constants.BOOTSTRAP_URL
        else fake_upstream(method, url, **kw)
    )
    run_report(client, source=source, num_replacements=15)
    _, sections = parse_report((tmp_path / "reports" / "GW_9_report.txt").read_text())
    team = next(section for section in sections if section["title"] == "My Team")
    row = next(row for row in team["tables"][0]["rows"] if row[0] == "Fixture P02")
    assert row[4] == ""
    replacement = next(
        section
        for section in sections
        if section["title"].startswith("Replace: Fixture P02")
    )
    assert "market price unavailable" in replacement["title"]
    if source == "live":
        assert "Fixture P21 - £0.7m more" in replacement["recommendations"]
        assert "Fixture P17" not in replacement["recommendations"]
    else:
        assert (
            replacement["note"]
            == "Market price unavailable; affordability not checked."
        )
        assert not replacement["tables"]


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


def test_preseason_wildcard_targets_first_deadline(analysis: tuple) -> None:
    client, upstream, _, _ = analysis
    data = deepcopy(BOOTSTRAP)
    now = int(time.time())
    data["events"] = [
        {"id": 1, "deadline_time_epoch": now + 600},
        {"id": 2, "deadline_time_epoch": now + 1200},
    ]
    upstream.side_effect = lambda method, url, **kw: (
        Mock(status_code=200, **{"json.return_value": data})
        if url == web.constants.BOOTSTRAP_URL
        else fake_upstream(method, url, **kw)
    )
    report = run_report(client, mode="wildcard", team_cost=99.5)
    assert "Target gameweek: GW 1" in report


def test_finished_season_does_not_target_the_final_round(analysis: tuple) -> None:
    client, upstream, _, _ = analysis
    data = deepcopy(BOOTSTRAP)
    data["events"] = [{"id": 38, "is_current": True, "finished": True}]
    upstream.side_effect = lambda method, url, **kw: (
        Mock(status_code=200, **{"json.return_value": data})
        if url == web.constants.BOOTSTRAP_URL
        else fake_upstream(method, url, **kw)
    )
    response = client.post("/analyze", data={"source": "public"}, follow_redirects=True)
    assert "No upcoming FPL deadline is available" in response.text
    assert response.request.path == "/"
    assert all(
        call.args[1] == web.constants.BOOTSTRAP_URL for call in upstream.call_args_list
    )


@pytest.mark.parametrize(
    "fixtures, unavailable",
    [([{"event": 9, "team_h": 1, "team_a": 2}], False), ({"bad": "payload"}, True)],
)
def test_unreliable_fixture_feed_keeps_lineup_without_inventing_blanks(
    analysis: tuple, fixtures: object, unavailable: bool
) -> None:
    client, upstream, _, _ = analysis
    upstream.side_effect = lambda method, url, **kw: (
        Mock(status_code=200, **{"json.return_value": fixtures})
        if url == web.constants.FIXTURE_URL
        else fake_upstream(method, url, **kw)
    )
    report = run_report(client, source="live")
    assert "<caption>Starting XI</caption>" in report
    assert "Blank gameweek" not in report
    assert ("Fixture data unavailable" in report) is unavailable


def test_out_of_range_fixture_does_not_create_weekly_blank(
    analysis: tuple, wildcard_upstream: tuple
) -> None:
    client, _, _, _ = analysis
    _, _, fixtures = wildcard_upstream
    fixture = next(
        f for f in fixtures if f["event"] == 38 and min(f["team_h"], f["team_a"]) <= 8
    )
    fixture["event"] = 39

    report = run_report(client, source="live")
    assert "<caption>Starting XI</caption>" in report
    assert "Blank gameweek" not in report
    assert "Fixture data unavailable" in report


def test_malformed_bootstrap_explains_why_analysis_cannot_start(
    analysis: tuple,
) -> None:
    client, upstream, ai, _ = analysis
    upstream.side_effect = lambda *_args, **_kw: Mock(
        status_code=200, **{"json.return_value": {"events": []}}
    )
    response = client.post("/analyze", data={"source": "live"}, follow_redirects=True)
    assert response.request.path == "/"
    assert "FPL returned invalid player or gameweek data." in response.text
    ai.assert_not_called()


def test_manual_wildcard_keeps_squad_when_ai_client_fails(
    analysis: tuple, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client, _, _, _ = analysis
    monkeypatch.setattr(
        web.settings, "ai_client", Mock(side_effect=RuntimeError(PRIVATE_MARKER))
    )
    report = run_report(client, mode="wildcard", team_cost=99.5)
    assert "Squad:" in report and "AI explanation unavailable" in report
    assert PRIVATE_MARKER not in report and PRIVATE_MARKER not in caplog.text


def test_manual_wildcard_keeps_tables_when_solver_fails(
    analysis: tuple, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client, _, ai, _ = analysis
    monkeypatch.setattr(
        wildcard_optimizer,
        "PULP_CBC_CMD",
        Mock(side_effect=PulpSolverError(PRIVATE_MARKER)),
    )
    report = run_report(client, mode="wildcard", team_cost=99.5)
    for position in ("GOALKEEPERS", "DEFENDERS", "MIDFIELDERS", "FORWARDS"):
        assert f"TOP {position}" in report
    assert "Wildcard optimizer unavailable" in report and "Squad:" not in report
    assert PRIVATE_MARKER not in report and PRIVATE_MARKER not in caplog.text
    ai.assert_not_called()


def test_manual_wildcard_ignores_nonfinite_objective_inputs(analysis: tuple) -> None:
    client, upstream, _, _ = analysis
    data = deepcopy(BOOTSTRAP)
    data["elements"][1]["points_per_game"] = "nan"
    upstream.side_effect = lambda method, url, **kw: (
        Mock(status_code=200, **{"json.return_value": data})
        if url == web.constants.BOOTSTRAP_URL
        else fake_upstream(method, url, **kw)
    )
    report = run_report(client, mode="wildcard", team_cost=99.5)
    assert "Squad:" in report and "Diagnostics:" in report


def test_manual_wildcard_excludes_explicitly_ineligible_buys(analysis: tuple) -> None:
    client, upstream, ai, _ = analysis
    data = deepcopy(BOOTSTRAP)
    goalkeepers = [p for p in data["elements"] if p["element_type"] == 1]
    for player in goalkeepers[1:]:
        player["can_transact"] = False
    upstream.side_effect = lambda method, url, **kw: (
        Mock(status_code=200, **{"json.return_value": data})
        if url == web.constants.BOOTSTRAP_URL
        else fake_upstream(method, url, **kw)
    )
    report = run_report(client, mode="wildcard", team_cost=99.5)
    assert "No feasible wildcard squad" in report
    ai.assert_not_called()


@pytest.fixture
def wildcard_upstream(analysis: tuple) -> tuple:
    _, upstream, _, _ = analysis
    data = deepcopy(BOOTSTRAP)
    data["events"] = [
        {"id": 37, "is_current": True},
        {"id": 38, "is_next": True, "deadline_time_epoch": int(time.time()) + 600},
    ]
    data["teams"].extend(
        {"id": club, "short_name": f"T{club}", "strength": 3} for club in range(9, 21)
    )
    for player in data["elements"]:
        player["ep_next"] = player["id"] / 2
    fixtures = []
    clubs = list(range(1, 21))
    for week in range(1, 20):
        for home, away in zip(clubs[:10], reversed(clubs[10:])):
            for gw, host, visitor in ((week, home, away), (week + 19, away, home)):
                fixtures.append(
                    {
                        "team_h": host,
                        "team_a": visitor,
                        "team_h_difficulty": 3,
                        "team_a_difficulty": 3,
                        "event": gw,
                        "finished": gw < 38,
                        "kickoff_time": "",
                    }
                )
        clubs = [clubs[0], clubs[-1], *clubs[1:-1]]
    picks = deepcopy(LIVE_PICKS)
    picks["transfers"]["bank"] = 401

    def upstream_response(method: str, url: str, **kwargs: Any) -> Mock:
        assert method == "GET"
        responses = {
            web.constants.BOOTSTRAP_URL: data,
            web.constants.FIXTURE_URL: fixtures,
            LIVE_URL: picks,
        }
        return Mock(status_code=200, **{"json.return_value": deepcopy(responses[url])})

    upstream.side_effect = upstream_response
    return data, picks, fixtures


def test_live_wildcard_run_history_privacy_and_optional_ai(
    analysis: tuple, wildcard_upstream: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, upstream, ai, _ = analysis
    monkeypatch.setattr(web.constants, "AI_MODEL", "mock-model")
    ai_client = Mock()
    monkeypatch.setattr(web.settings, "ai_client", lambda: (True, ai_client))
    notes = "- Private-account-safe notes\n\n- +2 projected points | minutes risk"
    ai.side_effect = [notes, RuntimeError(PRIVATE_MARKER), notes]
    monkeypatch.setattr(
        ratings,
        "compute_ml_ratings",
        lambda players, *_: [dict(p, rating=p["id"]) for p in players],
    )
    fields = {"mode": "wildcard", "wildcard_source": "live", "team_cost": 500}
    report = run_report(client, **fields)
    failed_ai = run_report(client, **fields)
    for text in (report, failed_ai):
        for expected in (
            "Live Wildcard Report - GW 38",
            "Horizon: GW 38",
            "Snapshot retrieved:",
            "UTC",
            "Current bank: £40.1m",
            "Total selling prices: £67.5m",
            "Rebuild budget: £107.6m",
            "Rest-of-season pick",
            "Ratings-based pick",
            "XI points",
            "vs Hold",
            "Estimated bank",
            "<td>Keep</td>",
            "<td>Out</td>",
            "<td>In</td>",
            "TOP GOALKEEPERS",
            "TOP DEFENDERS",
            "TOP MIDFIELDERS",
            "TOP FORWARDS",
            "AI Model: mock-model",
        ):
            assert expected in text
        assert "Verified selling prices" not in text
        assert PRIVATE_MARKER not in text and str(LIVE_ENTRY) not in text
        cards = re.findall(r'<h4 class="mb-0">\s*(.*?)\s*</h4>', text)
        assert cards[-1] == "🤖 AI Recommendations"
        summary = text.split("Fixed-squad comparison", 1)[1].split("</table>", 1)[0]
        assert "<p " not in summary
        assert "AI Model:" not in text.split("🤖 AI Recommendations", 1)[0]
    score_table = r"<caption>Projected XI points[^<]*</caption>.*?</table>"
    assert (
        re.search(score_table, report, re.S)[0]
        == re.search(score_table, failed_ai, re.S)[0]
    )
    manual = run_report(
        client, mode="wildcard", wildcard_source="manual", team_cost=100
    )
    for text in (manual, report):
        card = text.split("🤖 AI Recommendations", 1)[1]
        assert '<pre class="mb-0">AI Model: mock-model\nTotal cost:' in card
        for heading in ("\nSquad:", "\nDiagnostics:", "\nTop excluded candidates:"):
            assert heading in card
        assert f"AI Notes:\n{notes}" in card
    assert "AI Notes:\nAI explanation unavailable" in failed_ai
    live_input, prompt, client_for_live, _ = ai.call_args_list[0].args
    manual_input, manual_prompt, _, _ = ai.call_args_list[2].args
    assert prompt == manual_prompt
    assert client_for_live is ai_client.with_options.return_value
    payload = json.loads(live_input)
    manual_payload = json.loads(manual_input)
    assert payload.keys() == manual_payload.keys()
    assert payload["budget_limit"] is None and manual_payload["budget_limit"] == 100
    assert payload["diagnostics"]["total_cost"] is None
    assert payload["diagnostics"]["budget_left"] is None
    assert payload["diagnostics"]["objective_score"] > 0
    assert len(payload["selected_squad"]) == 15
    market = {p["id"]: p["now_cost"] / 10 for p in wildcard_upstream[0]["elements"]}
    assert all(
        player.keys() == manual_payload["selected_squad"][0].keys()
        and player["cost"] == market[player["id"]]
        for player in payload["selected_squad"]
    )
    assert payload["top_excluded"]
    assert all(
        private not in live_input
        for private in (str(LIVE_ENTRY), ACCESS, PRIVATE_MARKER)
    )
    assert [call.args[1] for call in upstream.call_args_list].count(LIVE_URL) == 2
    history = client.get("/").text
    assert "Live Wildcard Report - GW 38 (Run 2)" in history
    assert (
        f"AI Notes:\n{notes}"
        in client.get("/report/Live_Wildcard_GW_38_report.txt").text
    )


def test_archived_live_wildcard_uses_updated_cards(
    analysis: tuple, tmp_path: Path
) -> None:
    client, _, _, _ = analysis
    folder = tmp_path / "reports"
    folder.mkdir()
    report = folder / "Live_Wildcard_GW_38_report.txt"
    report.write_text(
        "Fixed-squad comparison\nOld forecast explanation.\n"
        "Projected XI points before captaincy and autosubs\nHold\t20\t0\t£1.0m\n\n"
        "Ratings-based pick\nAI Model: old-model. AI Notes: Archived notes.\n"
        "Squad and proposed moves\nKeep\tPlayer\tMID\tClub\t—\n\n"
        "Verified selling prices\nVerified selling prices\n"
        "Player\tMID\tClub\t£7.0m\n\n"
        "WILDCARD MODE\nTOP FORWARDS\n| Name | Pos |\n| Fixture | FWD |\n",
        encoding="utf-8",
    )
    html = client.get(f"/report/{report.name}").text
    before_ai, ai_card = html.split("🤖 AI Recommendations")
    assert "Old forecast explanation." not in html
    assert "Verified selling prices" not in html
    assert "£7.0m" not in html
    assert "<td>Fixture</td>" in before_ai
    assert "Archived notes." not in before_ai
    assert "AI Model: old-model\nAI Notes:\nArchived notes." in ai_card


@pytest.mark.parametrize("failure", ["finances", "deadline", "access"])
def test_live_wildcard_offers_explicit_manual_retry(
    analysis: tuple, wildcard_upstream: tuple, tmp_path: Path, failure: str
) -> None:
    client, upstream, ai, account = analysis
    data, picks, _ = wildcard_upstream
    if failure == "finances":
        picks["picks"][0].pop("selling_price")
    elif failure == "deadline":
        data["events"][1].update(is_next=False, finished=True)
    else:
        account.collection.update_one(
            {"_id": ACCOUNT_ID}, {"$set": {"connection.expires_at": 1}}
        )
    fields = {"mode": "wildcard", "wildcard_source": "live"}
    response = client.post("/analyze", data=fields)
    assert response.status_code == 200 and "Run with manual budget" in response.text
    assert 'value="wildcard" selected' in response.text
    assert 'value="manual" selected' in response.text
    assert not (tmp_path / "reports").exists()
    ai.assert_not_called()
    upstream.reset_mock()
    report = run_report(
        client, mode="wildcard", wildcard_source="manual", team_cost=99.5
    )
    assert "Manual Wildcard budget" in report
    assert all(call.args[1] != LIVE_URL for call in upstream.call_args_list)


def test_missing_fixtures_keep_live_ratings_available_without_ai(
    analysis: tuple, wildcard_upstream: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _, _, _ = analysis
    _, _, fixtures = wildcard_upstream
    fixtures.pop()
    monkeypatch.setattr(web.settings, "ai_client", lambda: (False, None))
    report = run_report(client, mode="wildcard", wildcard_source="live")
    assert (
        "Full-season comparison unavailable: The season fixture list is incomplete"
        in report
    )
    assert "AI Model: disabled (no API key)" in report
    assert "<caption>Squad and proposed moves</caption>" in report


def test_live_wildcard_projects_from_next_deadline_through_gw38(
    analysis: tuple, wildcard_upstream: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _, _, _ = analysis
    data, _, fixtures = wildcard_upstream
    deadline = data["events"][1]["deadline_time_epoch"]
    data["events"] = [
        {
            "id": week,
            "finished": week == 1,
            "is_next": week == 2,
            "deadline_time_epoch": deadline,
        }
        for week in range(1, 39)
    ]
    for fixture in fixtures:
        fixture["finished"] = fixture["event"] == 1
    monkeypatch.setattr(web.settings, "ai_client", lambda: (False, None))
    report = run_report(client, mode="wildcard", wildcard_source="live")
    assert "Horizon: GW 2–38" in report
    assert "Rest-of-season pick:" not in report  # No solver failure notice.
    assert "Full-season comparison unavailable" not in report
    assert (
        "<caption>Projected XI points before captaincy and autosubs</caption>" in report
    )


def test_public_report_with_ai_disabled_and_history(
    analysis: tuple, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, _, ai, _ = analysis
    monkeypatch.setattr(web.settings, "ai_client", lambda: (False, None))
    html = run_report(client, source="public", num_replacements=2)
    details = html.split('<div class="alert alert-info">', 1)[1].split("</div>", 1)[0]
    target, source, snapshot_week, timestamp = re.findall(r"<li>(.*?)</li>", details)
    assert target == "Target gameweek: GW 9"
    assert source == "Source: Public Team ID (deadline picks)"
    assert snapshot_week == "Snapshot gameweek: GW 8"
    assert re.fullmatch(
        r"Snapshot retrieved: \d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC", timestamp
    )
    cards = re.findall(r'<h4 class="mb-0">\s*(.*?)\s*</h4>', html)
    assert len(cards) == 4
    assert "My Team" in cards[0]
    assert all("Replace:" in card for card in cards[1:3])
    assert "AI Recommendations" in cards[3]
    assert "AI Model: disabled (no API key)" in html
    assert "AI features disabled" in html

    report = tmp_path / "reports" / "GW_9_report.txt"
    header, _, body = report.read_text().partition("\n\n")
    assert header.splitlines()[1:] == [target, source, snapshot_week, timestamp]
    retired_cards = (
        "Lineup recommendation",
        "Free transfer comparison",
        "Paid transfer assessment",
        "Chip advice",
    )
    assert all(title not in body for title in retired_cards)
    archived = tmp_path / "reports" / "GW_9_report_2.txt"
    archived.write_text(
        header
        + "\nBank: £1.1m\n\n"
        + "".join(f"{title}\nRetired content\n\n" for title in retired_cards)
        + body
    )
    archived_html = client.get(f"/report/{archived.name}").text
    assert details in archived_html
    assert re.findall(r'<h4 class="mb-0">\s*(.*?)\s*</h4>', archived_html) == cards
    assert "Retired content" not in archived_html

    file = tmp_path / "reports" / "GW_8_report.txt"
    file.write_text(
        "TRANSFER MODE\nFPL TEAM ASSESSMENT\n"
        "| Name | Pos |\n| Old | DEF |\nAI Response\n"
    )
    history = client.get("/report/GW_8_report.txt").get_data(as_text=True)
    assert "<td>Old</td>" in history and "Lineup recommendation" not in history
    assert ai.call_args.args[2:] == (None, False)


def test_only_projected_starters_are_in_public_transfer_payload(
    analysis: tuple,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, ai, _ = analysis
    monkeypatch.setattr(web.constants, "AI_MODEL", "test-model")
    reason = "The incoming player is projected for +1.5 points and has stronger form."

    def select_first_candidate(payload: str, *_: Any) -> str:
        for option in json.loads(payload)["options"].values():
            if option["candidates"]:
                return json.dumps(
                    {
                        "out": option["current"]["id"],
                        "in": option["candidates"][0]["id"],
                        "reason": reason,
                    }
                )
        pytest.fail("No assessed replacement candidates")

    ai.side_effect = select_first_candidate
    html = run_report(client, source="public", num_replacements=15)
    baseline = lineup.recommend_lineup(
        tuple(range(1, 16)), BOOTSTRAP["elements"], BOOTSTRAP["events"][1], []
    )
    baseline_names = {f"Fixture P{player_id:02}" for player_id in baseline.starter_ids}
    payload = json.loads(ai.call_args.args[0])
    assert len(baseline_names) == 11
    assert set(payload["options"]) == baseline_names
    assert set(re.findall(r"Replace: (Fixture P\d+)", html)) == baseline_names
    pair = json.loads(select_first_candidate(ai.call_args.args[0]))
    recommendation = (
        f"AI Recommendation: Fixture P{pair['out']:02} → Fixture P{pair['in']:02}"
    )
    expected = f"AI Model: test-model\n{recommendation}\nReason: {reason}"
    assert expected in html.split("AI Recommendations", 1)[1]
    assert expected in client.get("/report/GW_9_report.txt").text

    ai.side_effect = None
    ai.return_value = json.dumps({**pair, "in": 9999})
    html = run_report(client, source="public")
    assert "No validated AI pick for the hypothetical replacements." in html
    assert reason not in html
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
    assert "No replacement options to explain. The squad could not be matched" in html
    assert "Lineup recommendation" not in html and "Replace:" not in html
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
