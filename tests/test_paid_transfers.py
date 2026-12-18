import json
import re
from io import StringIO
from pathlib import Path
from typing import Optional
from unittest.mock import Mock

import pytest
import requests

import web
from ai import paid_transfer_advice
from models import free_transfers, lineup
from models.squad_snapshot import SquadSnapshot
from test_free_transfers import ELEMENTS, TARGET, element, fake_fpl, live_data
from test_squad_analysis import LIVE_ENTRY, LIVE_URL, PUBLIC_ENTRY, connected_account
from utils import free_transfer_report


def hit_elements(forward_points: int = 10) -> list:
    return [
        *ELEMENTS[:15],
        element(23, 4, 7, 50, forward_points),
        element(28, 2, 2, 50, 12),
        element(29, 1, 7, 100, 40),  # Affordable only by selling the reserve keeper.
    ]


def evaluate(
    payload: dict, elements: Optional[list] = None, source: str = "live"
) -> tuple:
    elements = hit_elements() if elements is None else elements
    snapshot = SquadSnapshot.from_fpl(payload, source, LIVE_ENTRY, 0)
    baseline = lineup.recommend_lineup(snapshot.player_ids, elements, TARGET)
    free, paid = free_transfers.plan_weekly_transfers(
        snapshot, baseline, elements, TARGET, []
    )
    return baseline, free, paid


@pytest.mark.parametrize("forward_points,net", [(10, 1), (9, 0), (8, -1)])
def test_hit_is_compared_to_best_free_instead_of_hold(
    forward_points: int, net: int
) -> None:
    elements = hit_elements(forward_points)
    _, free, paid = evaluate(live_data(limit=1), elements)
    assert paid.baseline == free.best_no_hit
    assert free.gain(paid.baseline) == 7
    best = paid.options[0]
    assert best.bundle.transfer_count == 2
    assert best.bundle.bank == 30
    assert (best.gross_gain, best.incremental_cost, best.net_gain) == (net + 4, 4, net)
    output = StringIO()
    names = {p["id"]: p["web_name"] for p in elements}
    free_transfer_report.write_paid_comparison(output, paid, 9, names, None)
    assert ("No displayed hit is projected to beat" in output.getvalue()) == (net <= 0)


def test_incurred_hit_is_separate_and_paid_options_rank_by_net() -> None:
    _, free, paid = evaluate(live_data(limit=1, made=3), hit_elements(8))
    assert paid.baseline == free.hold
    assert paid.incurred_cost == 8
    best = paid.options[0]
    assert (best.bundle.transfer_count, best.incremental_cost, best.net_gain) == (
        1,
        4,
        3,
    )
    two = next(option for option in paid.options if option.bundle.transfer_count == 2)
    assert (two.gross_gain, two.incremental_cost, two.net_gain) == (10, 8, 2)


@pytest.mark.parametrize("made,counts", [(0, {1, 2}), (19, {1}), (20, set())])
def test_paid_moves_are_bounded_by_search_and_weekly_caps(
    made: int, counts: set
) -> None:
    _, _, paid = evaluate(live_data(limit=0, made=made), ELEMENTS)
    assert {option.bundle.transfer_count for option in paid.options} == counts
    if not counts:
        assert "cap has been reached" in paid.notice


@pytest.mark.parametrize(
    "fields,note,free_available",
    [
        ({"cost": None}, "points cost", True),
        ({"cost": 0}, "points cost", True),
        ({"cost": 8}, "points cost", True),
        ({"limit": None}, "could not be confirmed", False),
        ({"status": "limited"}, "allows paid moves", True),
        ({"status": "unlimited"}, "unlimited", False),
    ],
)
def test_unknown_or_ineligible_state_has_no_definitive_hit_advice(
    fields: dict, note: str, free_available: bool
) -> None:
    _, free, paid = evaluate(live_data(**{"limit": 1, **fields}))
    assert not paid.options and paid.incurred_cost is None
    assert note in paid.notice
    assert bool(free.bundles) == free_available


def test_transfer_chip_prevents_paid_evaluation() -> None:
    _, free, paid = evaluate({**live_data(), "active_chip": "freehit"})
    assert not free.bundles and not paid.options
    assert "Free Hit is active or pending" in paid.notice


def test_holding_wins_no_hit_ties_and_a_negative_free_comparison() -> None:
    elements = [*ELEMENTS[:15], element(23, 4, 7, 50, 5), element(28, 2, 2, 50, 4)]
    _, free, paid = evaluate(live_data(limit=1), elements)
    assert free.bundles and paid.options
    assert paid.baseline == free.hold


def test_paid_search_excludes_bench_sales_and_unaffordable_buys() -> None:
    baseline, _, paid = evaluate(live_data(limit=1))
    assert 2 not in baseline.starter_ids
    assert paid.options
    for option in paid.options:
        sold, bought = map(set, zip(*option.bundle.moves))
        assert sold <= set(baseline.starter_ids)
        assert not bought & (set(range(1, 16)) | {29})

    _, _, paid = evaluate(live_data(limit=0), [*ELEMENTS[:15], hit_elements()[-1]])
    assert not paid.options


def test_paid_bundles_share_free_legality_and_allow_funded_upgrades() -> None:
    baseline, _, paid = evaluate(live_data(limit=1), ELEMENTS)
    assert paid.options
    funded = next(
        option.bundle
        for option in paid.options
        if set(option.bundle.moves) == {(3, 21), (8, 22)}
    )
    assert funded.bank == 0
    for option in paid.options:
        sold, bought = map(set, zip(*option.bundle.moves))
        assert sold <= set(baseline.starter_ids)
        assert not bought & (set(range(1, 16)) | {26})
        clubs = [
            p["team"]
            for p in ELEMENTS
            if p["id"] in (set(range(1, 16)) - sold) | bought
        ]
        assert all(clubs.count(club) <= 3 for club in clubs)


def hit_upstream(method: str, url: str, **kwargs: object) -> Mock:
    response = fake_fpl(method, url, **kwargs)
    if url == LIVE_URL:
        response.json.return_value = live_data(limit=1)
    elif url == web.constants.BOOTSTRAP_URL:
        response.json.return_value["elements"] = hit_elements()
    return response


@pytest.fixture
def mock_report(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Mock:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(web.app.extensions, "fpl_account", connected_account())
    monkeypatch.setattr(web, "_nav_deadline_cache", {"timestamp": 0, "data": {}})
    monkeypatch.setattr(requests, "request", hit_upstream)
    monkeypatch.setattr(
        requests, "get", lambda url, **kw: hit_upstream("GET", url, **kw)
    )
    monkeypatch.setattr(web.settings, "ai_client", lambda: (True, Mock()))
    ai = Mock(return_value='{"option_id":"Hit-2-1","reason":"net_gain"}')
    monkeypatch.setattr(web.ai_advisor, "ai_fpl_helper", ai)
    return ai


def test_report_arithmetic_is_identical_with_and_without_ai(
    mock_report: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = web.app.test_client()
    enabled = client.post("/analyze", data={"source": "live"}, follow_redirects=True)
    html = enabled.get_data(as_text=True)
    assert "AI hit assessment: Hit-2-1" in html
    assert "Best no-hit plan found: FT-1-1" in html
    assert "Estimated points already incurred: 0" in html
    payload, prompt, *_ = mock_report.call_args.args
    assert prompt == paid_transfer_advice.PAID_TRANSFER_PROMPT
    assert str(LIVE_ENTRY) not in payload
    data = json.loads(payload)
    assert set(data) == {"target_gameweek", "best_no_hit", "paid_options"}
    assert set(data["best_no_hit"]) == {"option_id", "moves", "xi_points"}
    best = data["paid_options"][0]
    assert set(best) == {
        "option_id",
        "moves",
        "xi_points",
        "gross_gain_vs_no_hit",
        "incremental_cost",
        "net_gain_vs_no_hit",
    }

    def paid_table(report: str) -> str:
        return report.split("<caption>Paid bundles compared")[1].split("</table>")[0]

    result = paid_table(html)
    assert re.search(r">\+5\.0000</td>\s*<td>4</td>\s*<td>\+1\.0000</td>", result)
    mock_report.reset_mock()
    monkeypatch.setattr(web.settings, "ai_client", lambda: (False, None))
    disabled = client.post("/analyze", data={"source": "live"}, follow_redirects=True)
    html = disabled.get_data(as_text=True)
    assert paid_table(html) == result
    assert "AI hit assessment:" not in html
    mock_report.assert_not_called()
    assert client.get(enabled.request.path).status_code == 200
    public = client.post(
        "/analyze",
        data={"source": "public", "team_id": PUBLIC_ENTRY},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "Hypothetical individual replacements only" in public
    assert "Paid transfer assessment" not in public
    assert all(
        call.args[1] != paid_transfer_advice.PAID_TRANSFER_PROMPT
        for call in mock_report.call_args_list
    )


@pytest.mark.parametrize(
    "forward_points,selection",
    [
        (8, {"option_id": "Hit-2-1", "reason": "net_gain"}),
        (9, {"option_id": "Hit-2-1", "reason": "net_gain"}),
        (10, {"option_id": "unknown", "reason": "net_gain"}),
        (10, {"option_id": "Hit-2-1", "reason": "private text"}),
    ],
)
def test_ai_cannot_endorse_unvalidated_or_nonpositive_hits(
    forward_points: int, selection: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    elements = hit_elements(forward_points)
    _, _, paid = evaluate(live_data(limit=1), elements)
    monkeypatch.setattr(
        web.ai_advisor, "request_transfer_selection", Mock(return_value=selection)
    )
    names = {p["id"]: p["web_name"] for p in elements}
    assert paid_transfer_advice.explain(paid, TARGET["id"], names) is None
