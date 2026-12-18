import json
import re
from collections import Counter
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest
from flask import Flask
from pymongo.collection import Collection

import test_fpl_account as account_fixtures
import web
from ai import chip_explanation
from models import chip_advice, free_transfers, lineup
from models.squad_snapshot import SquadSnapshot
from test_fpl_account import (
    ACCESS,
    BASE_URL,
    CODE,
    ENTRY,
    LIVE_CALL,
    MOCKED_RESPONSES,
    PROFILE,
    REFRESH,
    REFRESH_CALL,
    ROTATED,
    ROTATED_ACCESS,
    TOKEN_URL,
    _callback,
    _home,
    _post,
    _reply,
    _set_connection,
    _start,
)
from test_free_transfers import ELEMENTS, TARGET, live_data

# These are synthetic data using the observed /my-team field names.
EVENTS = [TARGET, *({"id": week} for week in range(10, 13))]
FIXTURES = tuple(
    {
        "event": event["id"],
        "team_h": club,
        "team_a": club + 1,
        "finished": False,
        "kickoff_time": "2027-01-02T13:30:00Z",
        "team_h_difficulty": 3,
        "team_a_difficulty": 3,
    }
    for event in EVENTS
    for club in range(1, 9, 2)
)
PLAYERS = [
    {**p, "form": "2" if p["id"] in range(21, 29) else p["ep_next"]} for p in ELEMENTS
]
app = account_fixtures.app
mongo = account_fixtures.mongo
upstream = account_fixtures.upstream


def chip_row(chip: str, second: bool = False, **fields: object) -> dict:
    return {
        "name": chip,
        "status_for_entry": "available",
        "played_by_entry": [],
        "number": 1,
        "start_event": 20 if second else (2 if chip in {"freehit", "wildcard"} else 1),
        "stop_event": 38 if second else 19,
        **fields,
    }


def chip_data(**transfers: object) -> dict:
    return {
        **live_data(**transfers),
        "chips": [chip_row(name) for name in chip_advice.CHIP_NAMES],
    }


def states(payload: dict, week: int, source: str = "live") -> dict:
    snapshot = SquadSnapshot.from_fpl(payload, source, ENTRY, 0)
    return {
        a.chip: (a.status, a.expiry)
        for a in chip_advice.chip_availability(snapshot, {"id": week, "is_next": True})
    }


def assess(payload: dict, players: list = PLAYERS, fixtures: tuple = FIXTURES) -> tuple:
    snapshot = SquadSnapshot.from_fpl(payload, "live", ENTRY, 0)
    baseline = lineup.recommend_lineup(snapshot.player_ids, players, TARGET, fixtures)
    free, paid = free_transfers.plan_weekly_transfers(
        snapshot, baseline, players, TARGET, fixtures
    )
    assessments = chip_advice.assess_chips(
        snapshot, TARGET, EVENTS, players, fixtures, baseline, free, paid
    )
    return {a.availability.chip: a for a in assessments}, baseline, free, paid


def test_window_expiry_and_consecutive_free_hit() -> None:
    payload = {
        **chip_data(),
        "chips": [
            chip_row("bboost"),
            chip_row("bboost", second=True),
            chip_row("3xc"),
            chip_row("wildcard"),
            chip_row("freehit"),
            chip_row("freehit", second=True),
        ],
    }
    assert states(payload, 19)["bboost"] == ("Available", 19)
    payload["chips"][-2] = chip_row(
        "freehit", status_for_entry="played", played_by_entry=[19]
    )
    assert states(payload, 20)["bboost"] == ("Available", 38)
    assert states(payload, 20)["3xc"] == ("Unknown", None)
    assert states(payload, 20)["freehit"] == ("Unavailable", 38)
    assert states(payload, 21)["freehit"] == ("Available", 38)
    assert states(payload, 38)["bboost"] == ("Available", 38)
    assert states(payload, 39)["bboost"] == ("Unknown", None)
    assert states(payload, 1)["wildcard"] == ("Unavailable", 19)
    assert states(chip_data(status="unlimited"), 9)["wildcard"] == ("Unavailable", 19)
    assert states({**chip_data(), "event": 8}, 9)["3xc"] == ("Unknown", None)
    assert states(
        {**chip_data(), "active_chip": "bboost"}, 9, "public"
    ) == dict.fromkeys(chip_advice.CHIP_NAMES, ("Unknown", None))


@pytest.mark.parametrize(
    "fields",
    [
        {"is_pending": True},
        {"status_for_entry": "active"},
        {"status_for_entry": "played", "played_by_entry": [9]},
    ],
)
def test_live_active_or_pending_blocks_other_chips(fields: dict) -> None:
    payload = {**chip_data(), "chips": [chip_row("wildcard", **fields)]}
    results, *_ = assess(payload)
    assert results["wildcard"].availability.status == "Active"
    assert results["bboost"].availability.status == "Unavailable"
    assert all(result.scenario is None for result in results.values())


def test_eligible_positive_gain_can_qualify_at_expiry() -> None:
    payload = {
        **chip_data(),
        "chips": [
            chip_row("bboost"),
            chip_row("3xc", status_for_entry="unavailable"),
            chip_row("freehit", status_for_entry="played", played_by_entry=[14]),
            chip_row("wildcard", played_by_entry=None),
        ],
    }
    snapshot = SquadSnapshot.from_fpl(payload, "live", ENTRY, 0)
    target = {"id": 19, "is_next": True}
    fixtures = tuple({**f, "event": 19} for f in FIXTURES if f["event"] == 9)
    baseline = lineup.recommend_lineup(snapshot.player_ids, PLAYERS, target, fixtures)
    boost, captain, hit, wildcard = chip_advice.assess_chips(
        snapshot, target, [target], PLAYERS, fixtures, baseline, None, None
    )
    assert 0 < boost.scenario.score < chip_advice.PLAY_MARGIN["bboost"]
    assert boost.decision == "Play" and "expires" in boost.rationale
    assert [a.availability.status for a in (captain, hit, wildcard)] == [
        "Unavailable",
        "Unavailable",
        "Unknown",
    ]
    assert all(a.scenario is None for a in (captain, hit, wildcard))


def test_baseline_chip_points_with_double_blank_and_uncertain_captain() -> None:
    # T1 doubles; T2 blanks. P08 has the double's next-GW projection rival
    # and is only 75% likely to appear. The others use per-fixture form.
    players = deepcopy(PLAYERS)
    for player in players:
        if player["team"] == 1:
            player.pop("ep_next")
        if player["id"] == 8:
            player.update(ep_next="20", chance_of_playing_next_round=75)
    fixtures = tuple(f for f in FIXTURES if not (f["event"] == 9 and f["team_h"] == 1))
    fixtures += (
        {"event": 9, "team_h": 1, "team_a": 8},
        {"event": 9, "team_h": 1, "team_a": 7},
    )
    payload = {**chip_data(), "chips": [chip_row("bboost"), chip_row("3xc")]}
    results, baseline, *_ = assess(payload, players, fixtures)
    assert baseline.captain_id == 8
    assert baseline.reserve_goalkeeper.points == 0
    bench_points = sum(p.points for p in baseline.outfield_bench)
    bb = results["bboost"].scenario
    assert bb.with_chip == (bench_points,)
    assert bb.without_chip == (bench_points * 0.25,)
    tc = results["3xc"].scenario
    assert tc.without_chip == (15 + 0.25 * 12,)
    assert tc.score == 18
    assert results["3xc"].decision == "Play"
    assert sum(a.decision == "Play" for a in results.values()) == 1


def test_rebuilds_are_affordable_and_compare_different_horizons() -> None:
    payload = chip_data()
    results, baseline, _, paid = assess(payload)
    by_id = {p["id"]: p for p in PLAYERS}
    sale = {p["element"]: p["selling_price"] for p in payload["picks"]}
    fh = results["freehit"].scenario
    wc = results["wildcard"].scenario
    assert fh.weeks == (9,) and wc.weeks == (9, 10, 11, 12)
    assert fh.squad != wc.squad
    winning_paid = paid.options[0]
    assert fh.comparison == winning_paid.bundle.option_id
    assert fh.without_chip == (winning_paid.bundle.projected_points,)
    assert fh.points_savings == winning_paid.incremental_cost
    assert fh.score == round(
        fh.with_chip[0] - fh.without_chip[0] + fh.points_savings, 4
    )
    assert any(p not in fh.squad for p in sale.keys() - set(baseline.starter_ids))
    for scenario in (fh, wc):
        sold = sale.keys() - set(scenario.squad)
        bought = set(scenario.squad) - sale.keys()
        assert sum(by_id[p]["now_cost"] for p in bought) <= sum(sale[p] for p in sold)
        assert Counter(by_id[p]["element_type"] for p in scenario.squad) == {
            1: 2,
            2: 5,
            3: 5,
            4: 3,
        }
        assert max(Counter(by_id[p]["team"] for p in scenario.squad).values()) <= 3
        assert 26 not in scenario.squad


def test_retaining_a_player_does_not_require_buying_them_back() -> None:
    payload = chip_data(bank=0)
    for pick in payload["picks"]:
        pick["selling_price"] = 40
    results, *_ = assess(payload, PLAYERS[:15])
    for chip in ("freehit", "wildcard"):
        scenario = results[chip].scenario
        assert set(scenario.squad) == set(range(1, 16))
        assert scenario.score == 0


def test_missing_finances_projection_schedule_and_free_hit_reversion() -> None:
    results, *_ = assess(chip_data(bank=None))
    assert results["bboost"].scenario is not None
    assert results["freehit"].scenario is None
    assert "selling prices" in results["wildcard"].rationale
    payload = chip_data()
    payload["picks"][1].pop("selling_price")
    assert assess(payload)[0]["wildcard"].scenario is None
    players = deepcopy(PLAYERS)
    players[1].pop("ep_next")
    players[1].pop("form")
    results, *_ = assess(chip_data(), players)
    assert results["bboost"].scenario is None
    assert "Projections are incomplete" in results["wildcard"].rationale
    results, *_ = assess(chip_data(limit=0, made=1))
    assert results["freehit"].scenario is None
    assert "pre-transfer squad" in results["freehit"].rationale
    assert results["wildcard"].scenario.points_savings >= 4
    results, *_ = assess(
        chip_data(), fixtures=tuple(f for f in FIXTURES if f["event"] == 9)
    )
    assert results["freehit"].scenario is not None
    assert results["wildcard"].scenario is None


@pytest.mark.parametrize(
    "reply",
    [
        "bad JSON",
        '{"option_id":"unknown","reason":"keep_chip"}',
        '{"option_id":"bboost","reason":"projected_gain","text":"arbitrary"}',
        '{"option_id":"bboost","reason":[]}',
    ],
)
def test_rejects_bad_chip_ai(monkeypatch: pytest.MonkeyPatch, reply: str) -> None:
    payload = {**chip_data(), "chips": [chip_row("bboost")]}
    results, *_ = assess(payload)
    provider = Mock(return_value=reply)
    monkeypatch.setattr(web.settings, "ai_client", lambda: (True, Mock()))
    monkeypatch.setattr(web.ai_advisor, "ai_fpl_helper", provider)
    assert chip_explanation.explain(tuple(results.values())) is None
    prompt_data = json.loads(provider.call_args.args[0])
    assert set(prompt_data) == {"availability", "scenarios"}
    assert prompt_data["scenarios"][0]["decision"] == "Hold"
    provider.return_value = '{"option_id":"bboost","reason":"projected_gain"}'
    assert chip_explanation.explain(tuple(results.values())) is None
    provider.return_value = '{"option_id":"bboost","reason":"keep_chip"}'
    assert "AI note — Bench Boost" in chip_explanation.explain(tuple(results.values()))


def test_connected_weekly_refresh_fallback_history_and_reconnect(
    app: Flask,
    mongo: Collection,
    upstream: tuple,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = app.test_client()
    responses, mocked = upstream
    responses[LIVE_CALL] = _reply(chip_data())
    responses[("GET", web.constants.BOOTSTRAP_URL)] = _reply(
        {
            "events": [{"id": 8, "is_current": True}, *EVENTS],
            "teams": [
                {"id": p, "short_name": f"T{p}", "strength": 3} for p in range(1, 9)
            ],
            "elements": PLAYERS,
        }
    )
    responses[("GET", web.constants.FIXTURE_URL)] = _reply(list(FIXTURES))
    responses[REFRESH_CALL] = _reply(ROTATED)
    monkeypatch.setattr(web.settings, "ai_client", lambda: (False, None))
    csrf, params = _start(client)
    assert "Live squad verified" in _post(
        client, "callback", csrf, callback_url=_callback(params["state"][0])
    )
    _set_connection(mongo, expires_at=1)
    assert "Expiring soon" in _home(client)

    def report(source: str) -> tuple:
        response = client.post(
            "/analyze",
            data={"source": source, "num_replacements": 1},
            base_url=BASE_URL,
            follow_redirects=True,
        )
        return response.request.path, response.get_data(as_text=True)

    path, live = report("live")
    assert path.startswith("/report/")
    assert (
        "Live account (editable squad)" in live
        and "Free transfers remaining: 2" in live
    )
    assert "Chip advice" in live and "Wildcard scenario squad" in live
    assert "Bench Boost" in live and "AI note" not in live
    assert mocked.call_args_list[-2].kwargs["headers"] == {
        "x-api-authorization": f"Bearer {ROTATED_ACCESS}"
    }
    xi = live.split("<caption>Starting XI</caption>")[1].split("</table>")[0]
    for caption in (
        "Hold and free transfer bundles",
        "Paid bundles compared with the best no-hit plan",
    ):
        table = live.split(f"<caption>{caption}</caption>")[1].split("</table>")[0]
        sold = re.findall(r"(Mock P\d+) →", table)
        assert sold
        for player in sold:
            assert player in xi

    responses[REFRESH_CALL] = _reply({"error": "invalid_grant"}, 400)
    _set_connection(mongo, expires_at=1)
    _, fallback = report("live")
    assert "Reconnect needed" in fallback and "Run with public snapshot" in fallback
    _, public = report("public")
    assert (
        "Public Team ID (deadline picks)" in public
        and "Public deadline picks only." in public
    )
    assert "scenario squad" not in public
    old = tmp_path / "reports" / "GW_8_report.txt"
    old.write_text("Old archived report", encoding="utf-8")
    assert (
        "Old archived report"
        in client.get(f"/report/{old.name}", base_url=BASE_URL).text
    )
    assert client.get(path, base_url=BASE_URL).text == live
    responses[REFRESH_CALL] = _reply(MOCKED_RESPONSES[REFRESH_CALL])
    csrf, params = _start(client)
    assert "Live squad verified" in _post(
        client, "callback", csrf, callback_url=_callback(params["state"][0])
    )
    invalid_ai = Mock(return_value="unvalidated provider response")
    monkeypatch.setattr(web.settings, "ai_client", lambda: (True, Mock()))
    monkeypatch.setattr(web.ai_advisor, "ai_fpl_helper", invalid_ai)
    _, reconnected = report("live")
    assert "Live account (editable squad)" in reconnected
    assert "Wildcard scenario squad" in reconnected
    assert "unvalidated provider response" not in reconnected
    assert any(
        call.args[1] == chip_explanation.CHIP_PROMPT
        for call in invalid_ai.call_args_list
    )
    assert all(
        call.args[0] == "GET" or call.args == ("POST", TOKEN_URL)
        for call in mocked.call_args_list
    )
    for private in (ACCESS, REFRESH, CODE, PROFILE, str(ENTRY)):
        assert private not in live and private not in fallback
