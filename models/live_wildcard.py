"""Verify a live rebuild and compare fixed squads independently of the web and AI."""

from collections import Counter
from dataclasses import dataclass, replace
from typing import Dict, Optional, Tuple

from config import constants
from models import lineup, wildcard_forecast, wildcard_optimizer
from models.free_transfers import CLUB_CAP, can_buy
from models.squad_snapshot import SquadSnapshot

POOL_LIMITS = {
    "GKP": constants.WILDCARD_POOL_GKP,
    "DEF": constants.WILDCARD_POOL_DEF,
    "MID": constants.WILDCARD_POOL_MID,
    "FWD": constants.WILDCARD_POOL_FWD,
}
CHEAP_PER_POSITION = 4
SOLVE_UNAVAILABLE = (
    "No verified optimal squad in the shortlist (solver limit, "
    "unavailable solver or infeasible constraints)."
)


class LiveWildcardUnavailable(ValueError):
    """The live snapshot cannot be used for this report."""


@dataclass(frozen=True)
class SquadOption:
    ids: Tuple[int, ...]
    bank: int
    points: Optional[float]
    optimization: Optional[dict] = None


@dataclass(frozen=True)
class Comparison:
    hold: SquadOption
    ratings: Optional[SquadOption]
    season: Optional[SquadOption]
    notices: Tuple[str, ...]


def verify_finances(snapshot: SquadSnapshot) -> Dict[int, int]:
    """Read the actual sale prices, without substituting market values."""
    sales = {pick.player_id: pick.selling_price for pick in snapshot.picks}
    if (
        snapshot.source != "live"
        or type(snapshot.bank) is not int
        or snapshot.bank < 0
        or len(snapshot.picks) != 15
        or len(sales) != 15
        or any(type(price) is not int or price <= 0 for price in sales.values())
    ):
        raise LiveWildcardUnavailable(
            "Could not verify the live bank and all 15 individual selling prices."
        )
    return sales


def _candidate_pool(
    sales: dict, players: dict, sorted_players: dict, teams: dict, played: Counter
) -> list:
    public = {p["id"]: p for group in sorted_players.values() for p in group}
    shortlist = dict.fromkeys(sales)
    for position, limit in POOL_LIMITS.items():
        eligible = [
            players[p["id"]]
            for p in sorted_players[position]
            if p["id"] in players and p["id"] not in sales and can_buy(players[p["id"]])
        ]
        shortlist.update(dict.fromkeys(p["id"] for p in eligible[:limit]))
        regulars = [
            p
            for p in eligible
            if (wildcard_forecast.expected_minutes(p, played[p["team"]]) or 0) >= 45
            and p["id"] not in shortlist
        ]
        regulars.sort(key=lambda p: p["now_cost"])
        shortlist.update(dict.fromkeys(p["id"] for p in regulars[:CHEAP_PER_POSITION]))

    return [
        {
            **public.get(pid, {}),
            "id": pid,
            "team_id": players[pid]["team"],
            "team_name": teams[players[pid]["team"]],
            "web_name": players[pid].get("web_name", ""),
            "pos": constants.POS_MAP[players[pid]["element_type"]],
            # The public price can be missing even when an owned player's sale is known.
            "now_cost(m)": public.get(pid, {}).get("now_cost(m)"),
            # Retained players consume only their foregone sale proceeds.
            "cost_units": sales[pid] if pid in sales else players[pid]["now_cost"],
        }
        for pid in shortlist
    ]


def total_xi_points(ids: tuple, projections: tuple) -> Optional[float]:
    """Independently select and score a legal XI each week for a valid squad."""
    if not projections or any(not set(ids) <= week.keys() for week in projections):
        return None
    return round(
        sum(
            lineup.xi_points(lineup.select_starting_xi(week[pid] for pid in ids))
            for week in projections
        ),
        4,
    )


def _verified_pick(
    optimization: Optional[dict],
    snapshot: SquadSnapshot,
    sales: dict,
    players: dict,
    cap: int,
    projections: tuple,
) -> Optional[SquadOption]:
    ids = tuple(p["id"] for p in optimization["squad"]) if optimization else ()
    if (
        not ids
        or len(ids) != 15
        or len(set(ids)) != 15
        or not set(ids) <= players.keys()
    ):
        return None
    if Counter(constants.POS_MAP[players[pid]["element_type"]] for pid in ids) != (
        lineup.SQUAD_COUNTS
    ):
        return None
    if max(Counter(players[pid]["team"] for pid in ids).values()) > cap:
        return None
    incoming = set(ids) - sales.keys()
    if not all(can_buy(players[pid]) for pid in incoming):
        return None
    bank = snapshot.bank + sum(sales[pid] for pid in sales.keys() - set(ids))
    bank -= sum(players[pid]["now_cost"] for pid in incoming)
    if bank < 0:
        return None
    return SquadOption(ids, bank, total_xi_points(ids, projections))


def compare_squads(
    snapshot: SquadSnapshot,
    bootstrap: dict,
    sorted_players: dict,
    schedule: Optional[wildcard_forecast.Schedule],
    *,
    forecast_notice: str = "",
) -> Comparison:
    """Compare verified live squads over a common schedule, when available."""
    sales = verify_finances(snapshot)
    teams = {team["id"]: team.get("short_name", "") for team in bootstrap["teams"]}
    players = {
        p["id"]: p
        for p in bootstrap["elements"]
        if type(p.get("team")) is int
        and p["team"] in teams
        and p.get("element_type") in constants.POS_MAP
    }
    if (
        not sales.keys() <= players.keys()
        or Counter(constants.POS_MAP[players[pid]["element_type"]] for pid in sales)
        != lineup.SQUAD_COUNTS
    ):
        raise LiveWildcardUnavailable(
            "Could not verify the owned squad's positions or clubs."
        )

    cap = bootstrap.get("game_settings", {}).get("squad_team_limit", CLUB_CAP)
    if type(cap) is not int or cap <= 0:
        raise LiveWildcardUnavailable("Could not verify the current FPL club limit.")
    played = (
        schedule.played
        if schedule
        else Counter(
            dict.fromkeys(
                teams, sum(bool(event.get("finished")) for event in bootstrap["events"])
            )
        )
    )
    pool = _candidate_pool(sales, players, sorted_players, teams, played)
    projections = (
        wildcard_forecast.project_horizon(
            {p["id"]: players[p["id"]] for p in pool}, schedule
        )
        if schedule
        else ()
    )
    budget = snapshot.bank + sum(sales.values())
    notices = [forecast_notice] if forecast_notice else []
    over_cap = max(Counter(players[pid]["team"] for pid in sales).values()) > cap
    if over_cap:
        notices.append(
            f"Hold is over the {cap}-per-club limit. FPL permits keeping it unchanged; "
            "any rebuild must return to the limit."
        )

    hold = SquadOption(
        snapshot.player_ids,
        snapshot.bank,
        total_xi_points(snapshot.player_ids, projections),
    )
    ratings_result = wildcard_optimizer.optimize_live_squad(pool, budget, cap)
    ratings = _verified_pick(ratings_result, snapshot, sales, players, cap, projections)
    if ratings:
        ratings = replace(ratings, optimization=ratings_result)
    else:
        notices.append(f"Ratings-based pick: {SOLVE_UNAVAILABLE}")
    if not schedule:
        return Comparison(hold, ratings, None, tuple(notices))
    if hold.points is None or (ratings and ratings.points is None):
        notices.append(
            "Full-season comparison unavailable: "
            "missing projections for Hold or the ratings pick."
        )
        if ratings:
            ratings = replace(ratings, points=None)
        return Comparison(
            SquadOption(hold.ids, hold.bank, None), ratings, None, tuple(notices)
        )

    covered = set.intersection(*(set(week) for week in projections))
    season_pool = [p for p in pool if p["id"] in covered]
    if len(season_pool) < len(pool):
        notices.append(
            f"Excluded {len(pool) - len(season_pool)} candidates "
            "without complete projections."
        )
    week_scores = tuple(
        {pid: week[pid].points for pid in covered} for week in projections
    )
    season_result = wildcard_optimizer.optimize_live_squad(
        season_pool, budget, cap, week_scores
    )
    season = _verified_pick(season_result, snapshot, sales, players, cap, projections)
    if season is None or season.points is None:
        notices.append(f"Rest-of-season pick: {SOLVE_UNAVAILABLE}")
        return Comparison(hold, ratings, None, tuple(notices))
    if not over_cap and hold.points >= season.points:
        season = hold
    return Comparison(hold, ratings, season, tuple(notices))
