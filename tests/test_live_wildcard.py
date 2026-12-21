from collections import Counter
from dataclasses import replace
from itertools import permutations

import pulp
import pytest

from config.constants import POS_MAP
from models import lineup, live_wildcard, wildcard_forecast
from models.squad_snapshot import SquadSnapshot


@pytest.fixture
def rebuild() -> tuple:
    positions = [1] * 2 + [2] * 5 + [3] * 5 + [4] * 3
    players = [
        {
            "id": pid,
            "team": pid,
            "element_type": position,
            "now_cost": 80,
            "ep_next": 3,
            "total_points": 15,
            "minutes": 450,
            "status": "a",
        }
        for pid, position in enumerate(positions, 1)
    ]
    for pid, ep, points, cost in [(16, 12, 5, 72), (17, 5, 45, 72), (18, 30, 99, 73)]:
        players.append(
            dict(players[2], id=pid, ep_next=ep, total_points=points, now_cost=cost)
        )
    sorted_players = {
        pos: [
            dict(p, rating=p["ep_next"], pos=pos)
            for p in players
            if POS_MAP[p["element_type"]] == pos
        ]
        for pos in lineup.SQUAD_COUNTS
    }
    bootstrap = {"teams": [{"id": club} for club in range(1, 21)], "elements": players}
    snapshot = SquadSnapshot.from_fpl(
        {
            "picks": [{"element": pid, "selling_price": 70} for pid in range(1, 16)],
            "transfers": {"bank": 2},
        },
        "live",
        123,
        0,
    )
    matches = Counter(dict.fromkeys(range(1, 21), 1))
    schedule = wildcard_forecast.Schedule(
        (36, 37, 38),
        dict.fromkeys((36, 37, 38), matches),
        Counter(dict.fromkeys(range(1, 21), 5)),
    )
    return snapshot, bootstrap, sorted_players, schedule


def test_long_horizon_beats_short_term_leader_at_exact_live_budget(
    rebuild: tuple,
) -> None:
    snapshot, bootstrap, players, schedule = rebuild
    comparison = live_wildcard.compare_squads(*rebuild)
    assert 16 in comparison.ratings.ids and 17 not in comparison.ratings.ids
    assert 17 in comparison.season.ids and 16 not in comparison.season.ids
    assert 18 not in comparison.ratings.ids and 18 not in comparison.season.ids
    assert comparison.ratings.bank == comparison.season.bank == 0
    assert comparison.hold.bank == 2  # 14 retained players are not bought back at £8m.
    assert len(set(comparison.season.ids) & set(snapshot.player_ids)) == 14
    assert (
        Counter(
            POS_MAP[bootstrap["elements"][pid - 1]["element_type"]]
            for pid in comparison.season.ids
        )
        == lineup.SQUAD_COUNTS
    )
    assert comparison.season.points > comparison.ratings.points > comparison.hold.points

    next_only = replace(schedule, weeks=(36,))
    short = live_wildcard.compare_squads(snapshot, bootstrap, players, next_only)
    assert 16 in short.season.ids and short.season.points > short.hold.points


@pytest.mark.parametrize("incoming_points", [0, 3])
def test_hold_when_rebuild_loses_or_ties(rebuild: tuple, incoming_points: int) -> None:
    _, bootstrap, _, _ = rebuild
    for player in bootstrap["elements"][15:]:
        player.update(ep_next=incoming_points, total_points=5 * incoming_points)
    comparison = live_wildcard.compare_squads(*rebuild)
    assert comparison.season is comparison.hold
    assert comparison.ratings.ids != comparison.hold.ids


def test_cap_and_buying_eligibility(rebuild: tuple) -> None:
    _, bootstrap, _, _ = rebuild
    bootstrap["game_settings"] = {"squad_team_limit": 2}
    players = bootstrap["elements"]
    players[0]["team"] = players[1]["team"] = players[15]["team"] = 1
    players[16]["can_transact"] = False
    comparison = live_wildcard.compare_squads(*rebuild)
    assert set(comparison.ratings.ids) == set(comparison.hold.ids)
    assert comparison.season is comparison.hold


def test_infeasible_rebuild_keeps_grandfathered_hold_score(rebuild: tuple) -> None:
    _, bootstrap, _, _ = rebuild
    for player in bootstrap["elements"]:
        player["team"] = 1
    comparison = live_wildcard.compare_squads(*rebuild)
    assert comparison.hold.points is not None
    assert comparison.season is None and comparison.ratings is None
    assert "FPL permits keeping it unchanged" in comparison.notices[0]


def test_pool_includes_low_rated_regulars_but_not_cheap_nonplayers(
    rebuild: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot, bootstrap, players, schedule = rebuild
    monkeypatch.setitem(live_wildcard.POOL_LIMITS, "DEF", 0)
    bootstrap["elements"][15].update(minutes=0, total_points=0, now_cost=45)
    comparison = live_wildcard.compare_squads(snapshot, bootstrap, players, schedule)
    assert 17 in comparison.season.ids and 16 not in comparison.ratings.ids


def test_missing_finances_and_projections(rebuild: tuple) -> None:
    snapshot, bootstrap, players, schedule = rebuild
    with pytest.raises(live_wildcard.LiveWildcardUnavailable, match="selling prices"):
        live_wildcard.compare_squads(
            replace(snapshot, bank=None), bootstrap, players, schedule
        )
    bootstrap["elements"][0].pop("total_points")
    comparison = live_wildcard.compare_squads(*rebuild)
    assert comparison.season is None and comparison.hold.points is None
    assert comparison.ratings and comparison.ratings.points is None
    assert "missing projections" in comparison.notices[-1]


def test_feasible_incumbent_at_timeout_is_not_reported_as_optimal(
    rebuild: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    solve = pulp.LpProblem.solve

    def interrupted(problem: pulp.LpProblem, solver: pulp.LpSolver) -> int:
        status = solve(problem, solver)
        if any(v.name.startswith("xi_") for v in problem.variables()):
            assert solver.timeLimit == 8
            assert status == pulp.LpStatusOptimal
            problem.sol_status = pulp.LpSolutionIntegerFeasible
        return status

    monkeypatch.setattr(pulp.LpProblem, "solve", interrupted)
    comparison = live_wildcard.compare_squads(*rebuild)
    assert comparison.season is None
    assert comparison.ratings.points is not None and comparison.hold.points is not None
    assert "solver limit" in comparison.notices[-1]


def test_season_fixture_coverage_and_boundary() -> None:
    bootstrap = {
        "teams": [{"id": club} for club in range(1, 21)],
        "events": [{"id": week} for week in range(1, 39)],
    }
    fixtures = [
        {"team_h": home, "team_a": away, "event": 1, "finished": True}
        for home, away in permutations(range(1, 21), 2)
    ]
    fixtures[0].update(event=38, finished=False)
    fixtures[1].update(event=38, finished=False)
    schedule = wildcard_forecast.season_schedule(38, bootstrap, fixtures)
    assert schedule.weeks == (38,)
    assert schedule.matches[38][1] == 2 and schedule.matches[38][4] == 0
    with pytest.raises(wildcard_forecast.ForecastUnavailable, match="incomplete"):
        wildcard_forecast.season_schedule(38, bootstrap, fixtures[:-1])
    fixtures[-1]["event"] = None
    with pytest.raises(wildcard_forecast.ForecastUnavailable, match="no confirmed"):
        wildcard_forecast.season_schedule(38, bootstrap, fixtures)
    with pytest.raises(wildcard_forecast.ForecastUnavailable, match="gameweeks"):
        wildcard_forecast.season_schedule(38, dict(bootstrap, events=[]), fixtures)


def test_projection_respects_blanks_doubles_and_round_only_availability() -> None:
    player = {
        "id": 1,
        "team": 1,
        "element_type": 4,
        "ep_next": 4,
        "chance_of_playing_next_round": 50,
        "status": "i",
        "minutes": 180,
        "total_points": 18,
        "form": 99,
    }
    schedule = wildcard_forecast.Schedule(
        (36, 37, 38),
        {36: Counter({1: 2}), 37: Counter(), 38: Counter({1: 2})},
        Counter({1: 4}),
    )
    projections = wildcard_forecast.project_horizon({1: player}, schedule)
    assert [week[1].points for week in projections] == [4, 0, 9]
    player["ep_next"] = None
    projections = wildcard_forecast.project_horizon({1: player}, schedule)
    assert [week[1].points for week in projections] == [4.5, 0, 9]
