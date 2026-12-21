import json
import re
from io import StringIO
from pathlib import Path
from typing import Optional
from unittest.mock import Mock

import httpx
import numpy as np
import pytest
import requests
from openai import APIConnectionError, APIStatusError, APITimeoutError

import web
from ai import ai_advisor, free_transfer_advice, paid_transfer_advice
from models import free_transfers, lineup
from models.squad_snapshot import SquadSnapshot
from test_chip_advice import chip_row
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


HIT_SCHEDULE = [
    {
        "event": gw,
        "team_h": home,
        "team_a": home + 1,
        "finished": False,
        "kickoff_time": None,
        "team_h_difficulty": 3,
        "team_a_difficulty": 3,
    }
    for gw in range(9, 13)
    for home in range(1, 8, 2)
]


def hit_elements_with_form(forward_points: int = 10) -> list:
    return [
        {**p, "form": p["ep_next"], "points_per_game": p["ep_next"]}
        for p in hit_elements(forward_points)
    ]


def evaluate(
    payload: dict,
    elements: Optional[list] = None,
    source: str = "live",
    fixtures: Optional[list] = None,
) -> tuple:
    elements = hit_elements() if elements is None else elements
    fixtures = fixtures or []
    snapshot = SquadSnapshot.from_fpl(payload, source, LIVE_ENTRY, 0)
    baseline = lineup.recommend_lineup(snapshot.player_ids, elements, TARGET, fixtures)
    free, paid = free_transfers.plan_weekly_transfers(
        snapshot, baseline, elements, TARGET, fixtures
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
    free_transfer_report.write_paid_comparison(output, paid, names, None)
    section, _ = free_transfer_report.extract_paid_comparison(output.getvalue())
    assert section["tables"][0]["rows"][0][3:6] == [
        f"{net + 4:+.4f}",
        "4",
        f"{net:+.4f}",
    ]


def test_incurred_hit_is_separate_and_paid_options_rank_by_net() -> None:
    _, free, paid = evaluate(live_data(limit=1, made=3), hit_elements(8))
    assert paid.baseline == free.hold
    assert paid.incurred_cost == 8
    output = StringIO()
    names = {p["id"]: p["web_name"] for p in hit_elements(8)}
    free_transfer_report.write_paid_comparison(output, paid, names, None)
    assert "Estimated points already incurred: 8." in output.getvalue()
    assert "excluded from the comparison." in output.getvalue()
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
        response.json.return_value = {
            **live_data(limit=1),
            "chips": [chip_row("bboost")],
        }
    elif url == web.constants.BOOTSTRAP_URL:
        response.json.return_value["elements"] = hit_elements_with_form()
    elif url == web.constants.FIXTURE_URL:
        response.json.return_value = HIT_SCHEDULE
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
    client = Mock()
    monkeypatch.setattr(web.settings, "ai_client", lambda: (True, client))
    monkeypatch.setattr(web.constants, "AI_MODEL", "gpt-6.2-sol")
    return client.with_options.return_value.responses.create


def test_live_report_preserves_commentary_and_numbers_across_ai_outcomes(
    mock_report: Mock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client = web.app.test_client()
    chosen_facts = ("save_transfer", "one_week_charge", "bboost")
    # Keep the ratings' random tie-breaking fixed across repeated reports.
    monkeypatch.setattr(
        np.random, "normal", lambda *args: np.random.default_rng(0).normal(*args)
    )

    def reply(*, input: list, **kwargs: object) -> Mock:
        # GPT-6.2 rejects custom sampling parameters before reading the prompt.
        if "temperature" in kwargs:
            request = httpx.Request("POST", "https://example.test/zen/v1/responses")
            raise APIStatusError(
                "Unsupported parameter: temperature",
                response=httpx.Response(400, request=request),
                body=None,
            )
        payload = json.loads(input[1]["content"])
        assert str(LIVE_ENTRY) not in input[1]["content"]
        observations = [fact for fact in chosen_facts if fact in payload["facts"]]
        assert len(observations) == 1
        pick = payload["eligible_picks"][0]
        if observations == ["one_week_charge"]:
            assert "+1.00 projected pts net vs no hit in GW 9." in (
                payload["facts"]["one_week_charge"]
            )
            pick = next(
                p for p in payload["eligible_picks"] if p["reason"] == "net_gain"
            )
        return Mock(
            output_text=json.dumps({"pick": pick, "observations": observations})
        )

    def generate() -> tuple:
        response = client.post(
            "/analyze", data={"source": "live"}, follow_redirects=True
        )
        assert response.request.path.startswith("/report/")
        html = response.text
        assert client.get(response.request.path).text == html
        path = tmp_path / response.request.path.replace("/report/", "reports/", 1)
        text = path.read_text(encoding="utf-8")
        for forbidden in ("AI Response", "AI Recommendations", "mock-private-error"):
            assert forbidden not in html and forbidden not in text
        stable = "\n".join(
            line
            for line in text.split("TRANSFER MODE", 1)[0].splitlines()
            if "\t" in line
        )
        return html, stable

    mock_report.side_effect = reply
    html, stable = generate()
    assert "\t5.00\t" in stable
    assert "(ep_next)" not in stable and "(ep_next)" not in html
    assert "The AI provider rejected the request (HTTP 400)." not in html
    assert re.search(
        r"<strong>AI Recommendation:</strong></p>\s*[^<]*<p [^>]+>Hold", html
    )
    assert (
        "<strong>AI Recommendation:</strong> Mock P03 → Mock P28; Mock P13 → Mock P23"
        " — 4-pt hit, +1.00 projected pts net vs no hit in GW 9." in html
    )
    assert "Bench Boost: Hold ·" in html
    assert "AI horizon preview:" not in html and "AI note —" not in html
    assert "Compare options" not in html
    assert html.count("AI commentary:") == 1
    assert "Approximate search:" not in html and "Play margins:" not in html
    for caption in (
        "Hold and free transfer bundles",
        "Paid bundles compared with the best no-hit plan",
        "Chip status and opportunity scores",
    ):
        assert f"<caption>{caption}</caption>" in html
    assert "horizon preview" not in html
    assert re.search(r">\+5\.0000</td>\s*<td>4</td>\s*<td>\+1\.0000</td>", html)
    assert "My Team" in html

    mock_report.side_effect = None
    mock_report.return_value = Mock(
        output_text=json.dumps(
            {
                "pick": {"option_id": "mock-private-error", "reason": "unvalidated"},
                "observations": [*chosen_facts, "mock-private-error"],
            }
        )
    )
    html, rejected = generate()
    assert rejected == stable
    for text in ("Save your free transfers", "Mock P03 → Mock P28", "Bench Boost:"):
        assert f"AI commentary: {text}" in html
    assert html.count("AI pick rejected: option not in the report.") == 3
    assert "Planner summary:" not in html
    assert "<strong>AI Recommendation:" not in html

    request = httpx.Request("POST", "https://example.test")
    for failure, reason in (
        (None, "The AI provider returned an unusable reply."),
        (
            APIConnectionError(message="mock-private-error", request=request),
            "The AI provider could not be reached.",
        ),
        (APITimeoutError(request=request), "The AI provider timed out."),
        (
            APIStatusError(
                "mock-private-error",
                response=httpx.Response(429, request=request),
                body=None,
            ),
            "The AI provider rejected the request (HTTP 429).",
        ),
    ):
        mock_report.side_effect = failure
        mock_report.return_value = Mock(output_text="malformed mock-private-error")
        html, failed = generate()
        assert failed == stable
        assert html.count(f"AI commentary unavailable: {reason}") == 3
        assert html.count("Planner summary:") == 2
        chip_card = html.split("Chip advice", 1)[1]
        assert "Recommendation</h5>" in chip_card
        assert "Bench Boost: Hold ·" in chip_card

    mock_report.reset_mock()
    monkeypatch.setattr(web.settings, "ai_client", lambda: (False, None))
    html, disabled = generate()
    assert disabled == stable
    assert html.count("AI commentary unavailable: AI is disabled") == 3
    assert html.count("Planner summary:") == 2
    mock_report.assert_not_called()
    public = client.post(
        "/analyze",
        data={"source": "public", "team_id": PUBLIC_ENTRY},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "Public Team ID (deadline picks)" in public
    assert "Paid transfer assessment" not in public
    assert "AI commentary unavailable:" not in public
    assert "<summary>Compare options</summary>" not in public
    mock_report.assert_not_called()


@pytest.mark.parametrize("made,paid_available", [(1, True), (20, False)])
def test_zero_free_transfers_skip_free_advice_and_keep_paid_independent(
    mock_report: Mock, monkeypatch: pytest.MonkeyPatch, made: int, paid_available: bool
) -> None:
    def upstream(method: str, url: str, **kwargs: object) -> Mock:
        response = hit_upstream(method, url, **kwargs)
        if url == LIVE_URL:
            response.json.return_value["transfers"]["made"] = made
        return response

    monkeypatch.setattr(requests, "request", upstream)
    monkeypatch.setattr(requests, "get", lambda url, **kw: upstream("GET", url, **kw))
    free_ai = Mock()
    monkeypatch.setattr(free_transfer_advice, "explain", free_ai)
    search = Mock(wraps=free_transfers._search)
    monkeypatch.setattr(free_transfers, "_search", search)
    mock_report.return_value = Mock(
        output_text='{"pick":null,"observations":["bboost"]}'
    )

    response = web.app.test_client().post(
        "/analyze", data={"source": "live"}, follow_redirects=True
    )
    assert response.request.path.startswith("/report/")
    assert "0 free transfers left for GW 9 — nothing to show." in response.text
    assert "<caption>Hold and free transfer bundles</caption>" not in response.text
    assert ("<caption>Paid bundles compared" in response.text) == paid_available
    assert "<caption>Chip status and opportunity scores</caption>" in response.text
    assert search.call_count == int(paid_available)
    if paid_available:
        assert search.call_args.args[-1] == 0  # Every searched move costs points.
    free_ai.assert_not_called()


def test_legacy_report_hides_retired_previews_and_compare_toggles(
    mock_report: Mock, tmp_path: Path
) -> None:
    path = tmp_path / "reports" / "GW_9_report.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        "Lineup recommendation\nProjected points account for availability.\n"
        "Starting XI\nCaptain\tMock P01\n\n"
        "Free transfer comparison\nCompare options:\nPreview: GW 9–12.\n"
        "Hold and free transfer bundles\nFT-1-1\tMock P03 → Mock P28\n"
        "Free transfer horizon preview\nFT-H-1-1\tArchived free preview\n\n"
        "Paid transfer assessment\nCompare options:\nGW 9–12 preview.\n"
        "Paid bundles compared with the best no-hit plan\n"
        "Hit-2-1\tMock P13 → Mock P23\n"
        "Paid transfer horizon preview\nHit-H-2-1\tArchived paid preview\n\n"
        "Chip advice\nCompare options:\nChip status and opportunity scores\n"
        "Bench Boost\tAvailable\n\n",
        encoding="utf-8",
    )
    html = web.app.test_client().get(f"/report/{path.name}").text
    for text in ("Starting XI", "FT-1-1", "Hit-2-1", "Bench Boost"):
        assert text in html
    assert "<th>Role</th>" in html and "<td>Captain</td>" in html
    for text in ("preview", "Compare options", "Projected points account"):
        assert text not in html
    mock_report.assert_not_called()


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
    names = {p["id"]: p["web_name"] for p in elements}
    mock = Mock(
        return_value=json.dumps(
            {"pick": selection, "observations": ["one_week_charge"]}
        )
    )
    monkeypatch.setattr(ai_advisor, "request_ai_text", mock)
    monkeypatch.setattr(web.settings, "ai_client", lambda: (True, Mock()))
    monkeypatch.setattr(web.constants, "AI_MODEL", "gpt-test")
    comment = paid_transfer_advice.explain(paid, TARGET["id"], names)
    report = comment.render_recommendation("Paid comparison")
    assert "AI Recommendation:" not in report
    assert "AI pick rejected:" in report
    assert "AI commentary: Mock P03 → Mock P28" in report


def test_positive_one_week_hit_can_be_recommended(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    elements = hit_elements()
    _, _, paid = evaluate(live_data(limit=1), elements)
    names = {p["id"]: p["web_name"] for p in elements}
    assert paid.options[0].net_gain > 0
    request = Mock(
        return_value=json.dumps(
            {
                "pick": {"option_id": "Hit-2-1", "reason": "net_gain"},
                "observations": ["one_week_charge"],
            }
        )
    )
    monkeypatch.setattr(ai_advisor, "request_ai_text", request)
    monkeypatch.setattr(web.settings, "ai_client", lambda: (True, Mock()))
    monkeypatch.setattr(web.constants, "AI_MODEL", "gpt-test")
    comment = paid_transfer_advice.explain(paid, TARGET["id"], names)
    assert comment.render_recommendation("Paid comparison") == (
        "AI Recommendation: Mock P03 → Mock P28; Mock P13 → Mock P23 — "
        "4-pt hit, +1.00 projected pts net vs no hit in GW 9."
    )
