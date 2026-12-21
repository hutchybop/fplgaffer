#!/usr/bin/env python3
"""Replay four-week Wildcard decisions with pre-deadline bootstrap captures."""

import argparse
from collections import Counter
from pathlib import Path
from statistics import mean

import numpy as np

from config import constants, settings
from design.backtests.ep_next_backtest import (
    API,
    DEFAULT_OUTPUT,
    load_json,
    load_snapshots,
    season_start,
)
from models import lineup, live_wildcard, ratings, sort, wildcard_forecast
from models.free_transfers import CLUB_CAP, can_buy
from models.squad_snapshot import SquadSnapshot


def sample_squad(bootstrap: dict, gameweek: int, seed: int) -> SquadSnapshot:
    """Draw a legal ownership-weighted squad at 100m, treating market as sale value."""
    rng = np.random.default_rng(seed)
    options = [
        p
        for p in bootstrap["elements"]
        if can_buy(p) and float(p["selected_by_percent"]) > 0
    ]
    for _ in range(500):
        clubs = Counter()
        squad = []
        for pos, count in lineup.SQUAD_COUNTS.items():
            for _ in range(count):
                choices = [
                    p
                    for p in options
                    if constants.POS_MAP.get(p["element_type"]) == pos
                    and clubs[p["team"]] < CLUB_CAP
                    and p not in squad
                ]
                weights = np.array([float(p["selected_by_percent"]) for p in choices])
                pick = choices[rng.choice(len(choices), p=weights / weights.sum())]
                squad.append(pick)
                clubs[pick["team"]] += 1
        bank = 1000 - sum(p["now_cost"] for p in squad)
        if bank >= 0:
            return SquadSnapshot.from_fpl(
                {
                    "event": gameweek,
                    "picks": [
                        {"element": p["id"], "selling_price": p["now_cost"]}
                        for p in squad
                    ],
                    "transfers": {"bank": bank},
                },
                "live",
                0,
                0,
            )
    raise ValueError(
        f"Could not sample a feasible squad for GW {gameweek}, seed {seed}"
    )


def actual_points(ids: tuple, projections: tuple, weeks: tuple, actual: dict) -> int:
    """Score only the XIs picked from the start snapshot, using finalized FPL points."""
    return sum(
        actual[gw][p.player_id]
        for gw, projected in zip(weeks, projections)
        for p in lineup.select_starting_xi(projected[pid] for pid in ids)
    )


def replay(cache: Path, offline: bool) -> None:
    """Compare paired actual totals across the 2026/27 GW2–12 start windows."""
    official = load_json(cache / "bootstrap.json", API + "bootstrap-static/", offline)
    events = {e["id"]: e for e in official["events"]}
    captured = load_snapshots(cache, season_start(official), events, offline)
    actual = {}
    for week in range(2, 16):
        if not (events[week]["finished"] and events[week]["data_checked"]):
            raise ValueError(f"GW {week} was not finalized in the official bootstrap.")
        data = load_json(
            cache / f"2026/gw{week}.json", API + f"event/{week}/live/", offline
        )
        actual[week] = {p["id"]: p["stats"]["total_points"] for p in data["elements"]}

    scores = []
    skipped = 0
    for target in range(2, 13):
        snapshot = captured[target]
        bootstrap = snapshot.bootstrap
        weeks = tuple(range(target, target + 4))
        # No dated fixture API captures: published season format plus normal
        # rounds only. Don't feed revised fixture dates or difficulty into picks.
        clubs = [team["id"] for team in bootstrap["teams"]]
        finished = sum(e["finished"] for e in bootstrap["events"] if e["id"] < target)
        schedule = wildcard_forecast.Schedule(
            weeks,
            dict.fromkeys(weeks, Counter(dict.fromkeys(clubs, 1))),
            Counter(dict.fromkeys(clubs, finished)),
        )
        np.random.seed(target)  # Existing rating calculation adds small noise.
        public = settings.format_all_players(bootstrap, [])
        rated = sort.sort_players(
            ratings.compute_ml_ratings(public, constants.WC_WEIGHTS)
        )
        projections = wildcard_forecast.project_horizon(
            {
                p["id"]: p
                for p in bootstrap["elements"]
                if p["element_type"] in constants.POS_MAP
            },
            schedule,
        )
        for sample in range(3):
            hold = sample_squad(bootstrap, target, 100 * target + sample)
            comparison = live_wildcard.compare_squads(hold, bootstrap, rated, schedule)
            if not (
                comparison.season
                and comparison.ratings
                and comparison.ratings.points is not None
            ):
                skipped += 1
                print(f"Skipped GW {target}, sample {sample + 1}: {comparison.notices}")
                continue
            row = tuple(
                actual_points(option.ids, projections, weeks, actual)
                for option in (comparison.hold, comparison.ratings, comparison.season)
            )
            scores.append(row)
            print(
                f"GW {target:2} sample {sample + 1}: "
                f"Hold {row[0]}, ratings {row[1]}, XI {row[2]}"
            )
    print(f"Comparable scenarios: {len(scores)}, skipped: {skipped}")
    for name, points in zip(("Hold", "Ratings", "Four-week XI"), zip(*scores)):
        print(f"{name}: total {sum(points)}, mean {mean(points):.2f}")
    for index, name in [(0, "Hold"), (1, "Ratings")]:
        gains = [row[2] - row[index] for row in scores]
        print(
            f"XI vs {name}: mean {mean(gains):+.2f}, "
            f"wins/ties/losses {sum(g > 0 for g in gains)}/"
            f"{gains.count(0)}/{sum(g < 0 for g in gains)}"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=DEFAULT_OUTPUT / "cache")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    replay(args.cache, args.offline)
