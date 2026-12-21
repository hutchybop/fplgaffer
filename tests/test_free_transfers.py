import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Optional
from unittest.mock import Mock

import pytest
import requests

import web
from ai import ai_advisor, free_transfer_advice
from models import free_transfers, lineup
from models.squad_snapshot import SquadSnapshot
from test_squad_analysis import (
    LIVE_ENTRY,
    LIVE_URL,
    PUBLIC_ENTRY,
    connected_account,
    public_url,
    run_report,
)

TARGET = {"id": 9, "is_next": True}


def element(player: int, position: int, club: int, price: int, points: int) -> dict:
    return {
        "id": player,
        "web_name": f"Mock P{player:02}",
        "element_type": position,
        "team": club,
        "now_cost": price,
        "ep_next": str(points),
        "minutes": 180,
        "total_points": points * 2,
        "status": "a",
    }


ELEMENTS = [
    element(1, 1, 1, 50, 5),
    element(2, 1, 2, 150, 1),
    element(3, 2, 3, 85, 5),
    element(4, 2, 4, 50, 5),
    element(5, 2, 5, 50, 5),
    element(6, 2, 6, 50, 5),
    element(7, 2, 7, 150, 1),
    element(8, 3, 8, 55, 6),
    element(9, 3, 1, 50, 6),
    element(10, 3, 1, 50, 6),
    element(11, 3, 2, 50, 6),
    element(12, 3, 3, 150, 1),
    element(13, 4, 4, 50, 5),
    element(14, 4, 5, 50, 5),
    element(15, 4, 6, 150, 1),
    element(21, 2, 7, 40, 0),  # Cheap downgrade; the retained bench DEF can start.
    element(22, 3, 8, 90, 15),  # Needs the £4.0m freed by selling P03.
    element(23, 4, 7, 50, 6),
    element(24, 4, 8, 90, 10),  # Cannot buy both P22 and P24 with one downgrade.
    element(25, 4, 1, 50, 40),  # Full club; selling a FWD will not free a place.
    {**element(26, 4, 8, 50, 50), "can_transact": False},
    element(27, 4, 2, 50, 7),
    element(28, 2, 2, 50, 8),  # P27 & P28 together would break the club cap.
]


def live_data(**transfers: object) -> dict:
    return {
        "picks": [
            {
                "element": player,
                "selling_price": {3: 80}.get(
                    player, 50 if player not in {2, 7, 12, 15} else 145
                ),
            }
            for player in range(1, 16)
        ],
        "transfers": {
            "bank": 0,
            "limit": 2,
            "made": 0,
            "status": "cost",
            "cost": 4,
            **transfers,
        },
    }


def fake_fpl(method: str, url: str, **kwargs: object) -> Mock:
    assert method == "GET"
    responses = {
        web.constants.BOOTSTRAP_URL: {
            "events": [{"id": 8, "is_current": True}, TARGET],
            "teams": [
                {"id": i, "short_name": f"T{i}", "strength": 3} for i in range(1, 9)
            ],
            "elements": ELEMENTS,
        },
        web.constants.FIXTURE_URL: [],
        LIVE_URL: live_data(),
        public_url(PUBLIC_ENTRY): {
            "picks": [{"element": player} for player in range(1, 16)],
            "entry_history": {"event": 8, "bank": 0, "event_transfers": 1},
        },
    }
    return Mock(status_code=200, **{"json.return_value": deepcopy(responses[url])})


def recommend(payload: dict, elements: list = ELEMENTS, source: str = "live") -> tuple:
    snapshot = SquadSnapshot.from_fpl(payload, source, LIVE_ENTRY, 0)
    baseline = lineup.recommend_lineup(snapshot.player_ids, elements, TARGET)
    return baseline, free_transfers.plan_free_transfers(
        snapshot, baseline, elements, TARGET, []
    )


@pytest.mark.parametrize(
    "fields,remaining,label",
    [
        ({"made": 2}, 0, "remaining: 0"),
        ({"made": 4}, 0, "remaining: 0"),
        ({"made": 1}, 1, "remaining: 1"),
        ({}, 2, "remaining: 2"),
        ({"status": "limited", "limit": 5}, 5, "remaining: 5"),
        ({"status": "unlimited", "limit": None}, None, "unlimited"),
        ({"status": None}, None, "could not be confirmed"),
        ({"status": "new-rule"}, None, "could not be confirmed"),
        ({"limit": 6}, None, "could not be confirmed"),
        ({"limit": None}, None, "could not be confirmed"),
        ({"made": None}, None, "could not be confirmed"),
    ],
)
def test_allowance(fields: dict, remaining: Optional[int], label: str) -> None:
    snapshot = SquadSnapshot.from_fpl(live_data(**fields), "live", LIVE_ENTRY, 0)
    allowance = free_transfers.free_allowance(snapshot, TARGET)
    assert allowance.remaining == remaining and label in allowance.note


@pytest.mark.parametrize(
    "chip,allowed",
    [
        ({"name": "wildcard", "status_for_entry": "active"}, False),
        (
            {"name": "wildcard", "status_for_entry": "available", "is_pending": True},
            False,
        ),
        ({"name": "freehit", "status_for_entry": "pending"}, False),
        ({"name": "wildcard", "status_for_entry": "played"}, True),
        ({"name": "bboost", "status_for_entry": "active"}, True),
    ],
)
def test_chip_state(chip: dict, allowed: bool) -> None:
    snapshot = SquadSnapshot.from_fpl(
        {**live_data(), "chips": [chip]}, "live", LIVE_ENTRY, 0
    )
    assert (free_transfers.free_allowance(snapshot, TARGET).remaining == 2) is allowed


def test_snapshot_must_match_upcoming_deadline() -> None:
    snapshot = SquadSnapshot.from_fpl(
        {**live_data(), "event": 8}, "live", LIVE_ENTRY, 0
    )
    assert free_transfers.free_allowance(snapshot, TARGET).remaining is None
    assert free_transfers.free_allowance(snapshot, {"id": 8}).remaining is None


def test_hold_and_every_allowed_bundle_size() -> None:
    for remaining in (0, 1, 2, 5):
        baseline, plan = recommend(live_data(limit=remaining))
        assert plan.hold.projected_points == baseline.projected_points
        assert plan.hold.bank == 0 and not plan.hold.moves
        assert {bundle.transfer_count for bundle in plan.bundles} == set(
            range(1, remaining + 1)
        )


def test_bundles_share_budget_and_recompute_xi_with_fixed_sale_pool() -> None:
    baseline, plan = recommend(live_data(limit=3))
    owned = set(range(1, 16))
    raw = {p["id"]: p for p in ELEMENTS}
    sale_prices = {p["element"]: p["selling_price"] for p in live_data()["picks"]}
    funded_upgrade = plan.bundles[free_transfers.OPTIONS_PER_SIZE]
    assert set(funded_upgrade.moves) == {(3, 21), (8, 22)}
    assert funded_upgrade.bank == 0 and plan.gain(funded_upgrade) == 5
    assert all(
        22 not in dict(bundle.moves).values()
        for bundle in plan.bundles
        if bundle.transfer_count == 1
    )
    assert 7 not in baseline.starter_ids and sale_prices[7] > raw[22]["now_cost"]

    for bundle in plan.bundles:
        sold, bought = map(set, zip(*bundle.moves))
        assert sold <= set(baseline.starter_ids)
        assert not bought & (owned | {26})
        if 25 in bought:
            assert sold & {1, 9, 10}
        assert len(sold) == len(bought) == bundle.transfer_count
        assert not {22, 24} <= bought
        if {27, 28} <= bought:
            assert sold & {2, 11}
        squad = (owned - sold) | bought
        assert all(
            sum(raw[p]["team"] == club for p in squad) <= 3 for club in range(1, 9)
        )
        assert (
            bundle.bank
            == sum(sale_prices[p] for p in sold)
            - sum(raw[p]["now_cost"] for p in bought)
            >= 0
        )
        recalculated = lineup.recommend_lineup(squad, ELEMENTS, TARGET)
        assert bundle.projected_points == recalculated.projected_points


def test_unknown_allowance_public_and_missing_finances() -> None:
    for payload, source, note in (
        (live_data(status="unknown"), "live", ""),
        (live_data(), "public", ""),
        (live_data(bank=None), "live", "Live bank unavailable."),
    ):
        _, plan = recommend(payload, source=source)
        assert not plan.bundles and plan.notice == note

    payload = live_data()
    payload["picks"][2].pop("selling_price")
    _, plan = recommend(payload)
    assert "Excluded starters" in plan.notice
    assert all(3 not in dict(bundle.moves) for bundle in plan.bundles)
    assert all(22 not in dict(bundle.moves).values() for bundle in plan.bundles)


def test_next_move_must_fix_club_overflow_but_holding_is_allowed() -> None:
    elements = [
        {**player, "team": 1} if player["id"] == 3 else player for player in ELEMENTS
    ]
    baseline, plan = recommend(live_data(), elements)
    assert plan.hold.projected_points == baseline.projected_points
    assert plan.bundles
    for bundle in plan.bundles:
        sold, bought = map(set, zip(*bundle.moves))
        assert len(sold & {1, 3, 9, 10}) > len(bought & {25})


@pytest.mark.parametrize(
    "output,expected",
    [
        ({"option_id": "Hold", "reason": "save_transfer"}, "Hold"),
        (
            {"option_id": "FT-2-1", "reason": "projected_gain"},
            "Mock P03 → Mock P21; Mock P08 → Mock P22",
        ),
        ({"option_id": "unknown", "reason": "projected_gain"}, None),
        ({"option_id": "Hold", "reason": "projected_gain"}, None),
        ("not JSON", None),
        (RuntimeError("mock-private-error"), None),
    ],
)
def test_live_report_with_mocked_upstream_and_ai(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    output: object,
    expected: Optional[str],
) -> None:
    if isinstance(output, dict):
        output = json.dumps({"pick": output, "observations": ["weekly_leader"]})
    ai = (
        Mock(side_effect=output)
        if isinstance(output, Exception)
        else Mock(return_value=output)
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(web.app.extensions, "fpl_account", connected_account())
    monkeypatch.setattr(web, "_nav_deadline_cache", {"timestamp": 0, "data": {}})
    monkeypatch.setattr(requests, "request", fake_fpl)
    monkeypatch.setattr(requests, "get", lambda url, **kw: fake_fpl("GET", url, **kw))
    monkeypatch.setattr(web.settings, "ai_client", lambda: (True, Mock()))
    monkeypatch.setattr(web.constants, "AI_MODEL", "gpt-test")
    monkeypatch.setattr(ai_advisor, "request_ai_text", ai)

    html = run_report(web.app.test_client(), source="live", num_replacements=15)
    assert "Projected points account for availability." not in html
    starting_xi = html.split("<caption>Starting XI</caption>")[1].split("</table>")[0]
    baseline_names = set(re.findall(r"Mock P\d+", starting_xi))
    comparison = html.split("<caption>Hold and free transfer bundles</caption>")[
        1
    ].split("</table>")[0]
    assert all(choice in comparison for choice in ("Hold", "FT-1-1", "FT-2-1"))
    assert set(re.findall(r"(Mock P\d+) →", comparison)) <= baseline_names
    assert set(re.findall(r"Replace: (Mock P\d+)", html)) <= baseline_names
    assert "Mock P03 → Mock P21; Mock P08 → Mock P22" in comparison

    free_card = html.split(">Free transfer comparison", 1)[-1].split(
        "Paid transfer assessment", 1
    )[0]
    if expected:
        assert re.search(
            rf"<strong>AI Recommendation:</strong></p>\s*"
            rf'<p class="mb-2">{re.escape(expected)}</p>\s*'
            r'<p class="mb-2">(?:Save your|Projects )',
            free_card,
        )
    else:
        assert "<strong>AI Recommendation:</strong>" not in free_card
    (args,) = [
        call.args
        for call in ai.call_args_list
        if call.args[1].startswith(free_transfer_advice.FREE_TRANSFER_PROMPT)
    ]
    payload = json.loads(args[0])
    assert {option["option_id"] for option in payload["eligible_picks"]} >= {
        "Hold",
        "FT-2-1",
    }
    assert "leads this week" in payload["facts"]["weekly_leader"]
    assert str(LIVE_ENTRY) not in args[0]
    assert "mock-private-error" not in html


def test_live_report_without_starting_xi_explains_missing_transfer_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(web.app.extensions, "fpl_account", connected_account())
    monkeypatch.setattr(web, "_nav_deadline_cache", {"timestamp": 0, "data": {}})
    monkeypatch.setattr(requests, "request", fake_fpl)
    monkeypatch.setattr(requests, "get", lambda url, **kw: fake_fpl("GET", url, **kw))
    monkeypatch.setattr(
        lineup,
        "recommend_lineup",
        Mock(side_effect=lineup.LineupUnavailable("No XI")),
    )
    ai = Mock(return_value='{"pick":null,"observations":["bboost"]}')
    monkeypatch.setattr(web.settings, "ai_client", lambda: (True, Mock()))
    monkeypatch.setattr(web.constants, "AI_MODEL", "gpt-test")
    monkeypatch.setattr(ai_advisor, "request_ai_text", ai)

    html = run_report(web.app.test_client(), source="live", num_replacements=0)
    assert html.count("AI commentary unavailable: No planner data to explain.") == 2
    assert html.count("Planner summary: The transfer comparison needs a projected") == 2
    assert "No chip is confirmed available to play." in html
    ai.assert_called_once()
