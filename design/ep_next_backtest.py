#!/usr/bin/env python3
"""Backtest raw FPL ep_next using public forecasts and finalized results."""

from __future__ import annotations

import argparse
import csv
import io
import json
import lzma
import math
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from tempfile import NamedTemporaryFile
from typing import Any, Dict, List, Optional, Tuple
from urllib.request import Request, urlopen

API = "https://fantasy.premierleague.com/api/"
ARCHIVE_REVISION = "333253c6fee1506d32ebccf7160cffd2b6dc4271"
ARCHIVE = (
    f"https://raw.githubusercontent.com/Randdalf/fplcache/{ARCHIVE_REVISION}/cache/"
)
ARCHIVE_START = "2026-08-21T17:30:00Z"
ARCHIVE_CAPTURES = (
    "8/21/1300",
    "8/28/1103",
    "9/4/1610",
    "9/12/1031",
    "9/18/1614",
    "10/10/0529",
    "10/17/0400",
    "10/23/1652",
    "10/31/0509",
    "11/6/0608",
    "11/21/0646",
    "11/27/0755",
    "12/1/0140",
    "12/5/0714",
    "12/12/0540",
)
CAPTURE_FORMAT = "%Y%m%dT%H%M%SZ"
DEFAULT_OUTPUT = Path(__file__).resolve().with_name("ep_next_backtest_output")

Record = Dict[str, Any]
Rows = List[Record]

ROW_FIELDS = (
    "season",
    "gameweek",
    "player_id",
    "player",
    "club",
    "position",
    "snapshot_source",
    "snapshot_utc",
    "deadline_utc",
    "lead_hours",
    "fixture_count",
    "minutes",
    "forecast",
    "actual",
    "signed_error",
    "absolute_error",
    "row_pct_error",
    "baseline_forecast",
    "baseline_absolute_error",
    "prior_result_weeks",
    "recently_played",
    "availability_included",
    "status",
)
COVERAGE_COUNTS = (
    "scored",
    "no_minutes",
    "missing_snapshot",
    "missing_forecast_player",
    "missing_result_player",
    "invalid_forecast",
    "invalid_result",
)
COVERAGE_FIELDS = (
    "season",
    "gameweek",
    "deadline_utc",
    "snapshot_utc",
    "snapshot_source",
    "lead_hours",
    "status",
    "snapshot_players",
    "result_players",
    "played_rows",
    *COVERAGE_COUNTS,
)
METRIC_FIELDS = (
    "rows",
    "forecast_total",
    "actual_total",
    "mean_forecast",
    "mean_actual",
    "overall_pct_error",
    "mae",
    "mean_signed_error",
    "paired_rows",
    "paired_forecast_mae",
    "baseline_mae",
    "mae_improvement",
)


@dataclass
class Snapshot:
    captured: datetime
    source: str
    bootstrap: Record


def utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def utc_text(value: datetime) -> str:
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def download(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": "FPLGaffer-ep-next-backtest/1"})
    with urlopen(request, timeout=30) as response:
        return response.read()


def load_json(path: Path, url: str, offline: bool, refresh: bool = False) -> Any:
    """Read or download JSON, validating it before storing the response."""
    fetch = not offline and (refresh or not path.exists())
    if fetch:
        content = download(url)
    else:
        if not path.exists():
            raise FileNotFoundError(f"Cached input missing: {path}")
        content = path.read_bytes()
    try:
        data = json.loads(lzma.decompress(content) if path.suffix == ".xz" else content)
    except (ValueError, lzma.LZMAError) as error:
        raise ValueError(f"Invalid JSON input from {url if fetch else path}") from error
    if fetch:
        atomic_write(path, content)
    return data


def season_start(bootstrap: Record) -> datetime:
    return utc(
        next(
            event["deadline_time"] for event in bootstrap["events"] if event["id"] == 1
        )
    )


def snapshot_target(snapshot: Snapshot, start: datetime) -> Optional[Record]:
    if season_start(snapshot.bootstrap) != start:
        return None
    targets = [event for event in snapshot.bootstrap["events"] if event["is_next"]]
    if len(targets) != 1 or snapshot.captured >= utc(targets[0]["deadline_time"]):
        return None
    return targets[0]


def capture_bootstrap(folder: Path) -> None:
    # Timestamp after the fetch so a response crossing the deadline is rejected.
    content = download(API + "bootstrap-static/")
    captured = datetime.now(timezone.utc)
    snapshot = Snapshot(captured, API + "bootstrap-static/", json.loads(content))
    target = snapshot_target(snapshot, season_start(snapshot.bootstrap))
    if target is None:
        raise ValueError("The live bootstrap has no unambiguous future is_next event.")
    path = folder / "captures" / f"{captured.strftime(CAPTURE_FORMAT)}.json"
    atomic_write(path, content)
    print(f"Saved GW{target['id']} forecast: {path}")


def load_snapshots(
    folder: Path, start: datetime, events: Dict[int, Record], offline: bool
) -> Dict[int, Snapshot]:
    snapshots: Dict[int, Snapshot] = {}

    def remember(snapshot: Snapshot, expected_gw: Optional[int] = None) -> None:
        target = snapshot_target(snapshot, start)
        if target is not None:
            gw = target["id"]
            deadline_matches = gw in events and (
                utc(target["deadline_time"]) == utc(events[gw]["deadline_time"])
            )
            if deadline_matches and (expected_gw is None or gw == expected_gw):
                if gw not in snapshots or snapshot.captured > snapshots[gw].captured:
                    snapshots[gw] = snapshot
                return
        if expected_gw is not None:
            print(
                f"Skipping unverified GW{expected_gw} forecast: {snapshot.source}",
                file=sys.stderr,
            )

    for path in sorted((folder / "captures").glob("*.json")):
        captured = datetime.strptime(path.stem, CAPTURE_FORMAT).replace(
            tzinfo=timezone.utc
        )
        remember(
            Snapshot(
                captured,
                f"{API}bootstrap-static/ ({path.name})",
                json.loads(path.read_bytes()),
            )
        )

    if start == utc(ARCHIVE_START):
        for gw, suffix in enumerate(ARCHIVE_CAPTURES, start=1):
            if gw not in events:
                continue
            captured = datetime.strptime(f"2026/{suffix}", "%Y/%m/%d/%H%M").replace(
                tzinfo=timezone.utc
            )
            if gw in snapshots and snapshots[gw].captured >= captured:
                continue
            relative = f"2026/{suffix}.json.xz"
            source = ARCHIVE + relative
            path = folder / "archive" / ARCHIVE_REVISION / relative
            if offline and not path.exists():
                print(f"No cached forecast for GW{gw}: {path}", file=sys.stderr)
                continue
            remember(Snapshot(captured, source, load_json(path, source, offline)), gw)
    return snapshots


def number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) else None


def prior_gameweeks(snapshot: Snapshot, gw: int) -> List[int]:
    return sorted(
        event["id"]
        for event in snapshot.bootstrap["events"]
        if event["id"] < gw and event["finished"] and event["data_checked"]
    )[-4:]


def gameweek_rows(
    season: str,
    event: Record,
    snapshot: Optional[Snapshot],
    results: Dict[int, Dict[int, Record]],
    fixture_counts: Counter,
) -> Tuple[Rows, Record]:
    gw = event["id"]
    actuals = results[gw]
    bootstrap = snapshot.bootstrap if snapshot else {}
    players = {player["id"]: player for player in bootstrap.get("elements", [])}
    clubs = {team["id"]: team["short_name"] for team in bootstrap.get("teams", [])}
    positions = {
        pos["id"]: pos["singular_name_short"]
        for pos in bootstrap.get("element_types", [])
    }
    deadline = utc(event["deadline_time"])
    snapshot_fields = {
        "snapshot_source": snapshot.source if snapshot else None,
        "snapshot_utc": utc_text(snapshot.captured) if snapshot else None,
        "deadline_utc": utc_text(deadline),
        "lead_hours": (
            (deadline - snapshot.captured).total_seconds() / 3600 if snapshot else None
        ),
    }
    previous_weeks = prior_gameweeks(snapshot, gw) if snapshot else []
    rows = []
    for player_id in sorted(players.keys() | actuals.keys()):
        player = players.get(player_id, {})
        stats = actuals.get(player_id, {})
        minutes = number(stats.get("minutes"))
        actual = number(stats.get("total_points"))
        forecast = number(player.get("ep_next"))
        history = [
            results[week][player_id]
            for week in previous_weeks
            if player_id in results.get(week, {})
        ]
        prior_scores = [
            points
            for result in history
            if (points := number(result.get("total_points"))) is not None
        ]
        recently_played = any(
            (number(result.get("minutes")) or 0) > 0 for result in history
        )

        if snapshot is None:
            status = "missing_snapshot"
        elif player_id not in players:
            status = "missing_forecast_player"
        elif player_id not in actuals:
            status = "missing_result_player"
        elif forecast is None:
            status = "invalid_forecast"
        elif minutes is None or minutes < 0 or actual is None:
            status = "invalid_result"
        else:
            status = "scored" if minutes > 0 else "no_minutes"

        error = (
            forecast - actual if forecast is not None and actual is not None else None
        )
        baseline = mean(prior_scores) if prior_scores else None
        rows.append(
            {
                "season": season,
                "gameweek": gw,
                "player_id": player_id,
                "player": player.get("web_name"),
                "club": clubs.get(player.get("team")),
                "position": positions.get(player.get("element_type")),
                **snapshot_fields,
                "fixture_count": (
                    fixture_counts[gw, player["team"]] if "team" in player else None
                ),
                "minutes": minutes,
                "forecast": forecast,
                "actual": actual,
                "signed_error": error,
                "absolute_error": abs(error) if error is not None else None,
                "row_pct_error": (
                    100 * abs(error) / abs(actual)
                    if error is not None and actual
                    else None
                ),
                "baseline_forecast": baseline,
                "baseline_absolute_error": (
                    abs(baseline - actual)
                    if baseline is not None and actual is not None
                    else None
                ),
                "prior_result_weeks": len(prior_scores),
                "recently_played": recently_played,
                "availability_included": recently_played
                and status in {"scored", "no_minutes"},
                "status": status,
            }
        )

    counts = Counter(row["status"] for row in rows)
    coverage = {
        "season": season,
        "gameweek": gw,
        **snapshot_fields,
        "status": "covered" if snapshot else "missing_snapshot",
        "snapshot_players": len(players),
        "result_players": len(actuals),
        "played_rows": sum((row["minutes"] or 0) > 0 for row in rows),
        **{field: counts[field] for field in COVERAGE_COUNTS},
    }
    return rows, coverage


def metrics(rows: Rows) -> Record:
    forecast_total = sum(row["forecast"] for row in rows)
    actual_total = sum(row["actual"] for row in rows)
    actual_magnitude = sum(abs(row["actual"]) for row in rows)
    absolute_error = sum(row["absolute_error"] for row in rows)
    paired = [row for row in rows if row["baseline_absolute_error"] is not None]
    paired_mae = mean(row["absolute_error"] for row in paired) if paired else None
    baseline_mae = (
        mean(row["baseline_absolute_error"] for row in paired) if paired else None
    )
    return {
        "rows": len(rows),
        "forecast_total": forecast_total,
        "actual_total": actual_total,
        "mean_forecast": forecast_total / len(rows) if rows else None,
        "mean_actual": actual_total / len(rows) if rows else None,
        "overall_pct_error": (
            100 * absolute_error / actual_magnitude if actual_magnitude else None
        ),
        "mae": absolute_error / len(rows) if rows else None,
        "mean_signed_error": (
            mean(row["signed_error"] for row in rows) if rows else None
        ),
        "paired_rows": len(paired),
        "paired_forecast_mae": paired_mae,
        "baseline_mae": baseline_mae,
        "mae_improvement": baseline_mae - paired_mae if paired else None,
    }


def breakdowns(scored: Rows, availability: Rows) -> Rows:
    groups = defaultdict(list)
    for row in scored:
        forecast_floor = math.floor(row["forecast"])
        lead_band = "Up to 6h" if row["lead_hours"] <= 6 else "Over 6h"
        groups["gameweek", row["gameweek"]].append(row)
        groups["position", row["position"] or "Unknown"].append(row)
        groups["fixture_count", row["fixture_count"]].append(row)
        groups["forecast_band", forecast_floor].append(row)
        groups["snapshot_lead", lead_band].append(row)
    for row in availability:
        if row["status"] == "no_minutes":
            group = "Blank" if row["fixture_count"] == 0 else "Club played"
            groups["availability_no_show", group].append(row)

    report = []
    for (dimension, label), rows in sorted(groups.items()):
        if dimension == "forecast_band":
            label = f"{label} to <{label + 1}"
        report.append({"dimension": dimension, "group": label, **metrics(rows)})
    return report


def player_summaries(rows: Rows) -> Rows:
    players = defaultdict(list)
    for row in rows:
        players[row["player_id"]].append(row)

    report = []
    for player_id, history in sorted(players.items()):
        played = sum((row["minutes"] or 0) > 0 for row in history)
        if not played:
            continue
        last_snapshot = next((row for row in reversed(history) if row["player"]), {})
        scored = [row for row in history if row["status"] == "scored"]
        report.append(
            {
                "player_id": player_id,
                "player": last_snapshot.get("player"),
                "club": last_snapshot.get("club"),
                "position": last_snapshot.get("position"),
                "gameweeks_played": played,
                **metrics(scored),
            }
        )
    return report


def write_csv(path: Path, fields: Tuple[str, ...], rows: Rows) -> None:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                key: (
                    f"{value:.6f}".rstrip("0").rstrip(".")
                    if isinstance(value, float)
                    else value
                )
                for key, value in row.items()
            }
        )
    atomic_write(path, output.getvalue().encode("utf-8"))


def summary(
    season: str, coverage: Rows, scored: Rows, availability: Rows, groups: Rows
) -> str:
    def show(value: Optional[float], suffix: str = "") -> str:
        return "—" if value is None else f"{value:.2f}{suffix}"

    headline = metrics(scored)
    availability_metrics = metrics(availability)
    no_shows = [row for row in availability if row["status"] == "no_minutes"]
    covered = [row for row in coverage if row["status"] == "covered"]
    gaps = ", ".join(
        str(row["gameweek"]) for row in coverage if row["status"] != "covered"
    )
    weekly = [
        row for row in groups if row["dimension"] == "gameweek" and row["paired_rows"]
    ]
    comparisons = Counter(
        (
            "tie"
            if math.isclose(row["mae_improvement"], 0, abs_tol=1e-9)
            else "win" if row["mae_improvement"] > 0 else "loss"
        )
        for row in weekly
    )
    blank_no_shows = sum(row["fixture_count"] == 0 for row in no_shows)
    positive = sum(row["forecast"] > 0 for row in no_shows)

    return "\n".join(
        [
            f"# FPL {season}: `ep_next` backtest",
            "",
            f"- Forecast coverage: {len(covered)}/{len(coverage)} finalized gameweeks.",
            f"- Finalized gameweeks missing a forecast: {gaps or 'none'}.",
            f"- Scored appearances: {len(scored):,} of "
            f"{sum(row['played_rows'] for row in coverage):,} with minutes.",
            f"- Overall error: **{show(headline['overall_pct_error'], '%')}**.",
            f"- Mean absolute error (points): **{show(headline['mae'])}**.",
            f"- Mean signed error: {show(headline['mean_signed_error'])} "
            "(forecast minus actual).",
            "",
            "## Baseline comparison",
            "",
            "The baseline is the player's average points over the four most recent "
            "gameweeks already finalized in the saved snapshot.",
            f"- On {headline['paired_rows']:,} paired appearances, `ep_next` MAE was "
            f"{show(headline['paired_forecast_mae'])} vs "
            f"{show(headline['baseline_mae'])} for the baseline.",
            f"- MAE improvement: {show(headline['mae_improvement'])} "
            "(positive favors `ep_next`).",
            f"- Gameweeks versus baseline: {comparisons['win']} wins, "
            f"{comparisons['tie']} ties, {comparisons['loss']} losses.",
            "",
            "## Availability check",
            "",
            "This view includes players with minutes in at least one baseline "
            "gameweek, including their no-shows in the target week.",
            f"- {len(availability):,} forecasts; {len(no_shows):,} no-shows "
            f"({blank_no_shows:,} blanks, "
            f"{len(no_shows) - blank_no_shows:,} where the club played).",
            f"- No-shows with a positive forecast: {positive:,}.",
            f"- Overall error: {show(availability_metrics['overall_pct_error'], '%')}; "
            f"MAE: {show(availability_metrics['mae'])}.",
            "",
            "Overall percentage error is total absolute error divided by total "
            "absolute actual points. It can exceed 100%. Zero-point appearances "
            "still contribute to the numerator.",
            "See `breakdowns.csv` for gameweeks, forecast bands, positions, fixture "
            "counts, and snapshot lead times.",
            "",
        ]
    )


def run(output: Path, offline: bool) -> None:
    cache = output / "cache"
    bootstrap = load_json(
        cache / "bootstrap.json", API + "bootstrap-static/", offline, True
    )
    start = season_start(bootstrap)
    season = f"{start.year}/{(start.year + 1) % 100:02d}"
    events = {
        event["id"]: event
        for event in bootstrap["events"]
        if event["finished"] and event["data_checked"]
    }
    if not events:
        raise ValueError(f"No finalized gameweeks found for {season}.")

    snapshots = load_snapshots(cache, start, events, offline)
    season_cache = cache / str(start.year)
    fixtures = load_json(
        season_cache / "fixtures.json", API + "fixtures/", offline, True
    )
    fixture_counts = Counter(
        (fixture["event"], fixture[side])
        for fixture in fixtures
        if fixture["event"] in events
        for side in ("team_h", "team_a")
    )
    results = {}
    for gw in sorted(events):
        data = load_json(
            season_cache / f"gw{gw}.json", API + f"event/{gw}/live/", offline
        )
        results[gw] = {player["id"]: player["stats"] for player in data["elements"]}

    rows, coverage = [], []
    for gw, event in sorted(events.items()):
        week_rows, week_coverage = gameweek_rows(
            season, event, snapshots.get(gw), results, fixture_counts
        )
        rows.extend(week_rows)
        coverage.append(week_coverage)

    scored = [row for row in rows if row["status"] == "scored"]
    availability = [row for row in rows if row["availability_included"]]
    groups = breakdowns(scored, availability)
    write_csv(output / "coverage.csv", COVERAGE_FIELDS, coverage)
    write_csv(output / "player_gameweeks.csv", ROW_FIELDS, rows)
    write_csv(
        output / "players.csv",
        ("player_id", "player", "club", "position", "gameweeks_played", *METRIC_FIELDS),
        player_summaries(rows),
    )
    write_csv(output / "breakdowns.csv", ("dimension", "group", *METRIC_FIELDS), groups)
    report = summary(season, coverage, scored, availability, groups)
    atomic_write(output / "summary.md", report.encode("utf-8"))
    print(report)
    print(f"Reports and cached inputs: {output.resolve()}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="report and cache directory (default: %(default)s)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--offline", action="store_true", help="reuse cached inputs without HTTP"
    )
    mode.add_argument(
        "--capture",
        action="store_true",
        help="save the current is_next forecast for a future backtest",
    )
    args = parser.parse_args()
    try:
        if args.capture:
            capture_bootstrap(args.output_dir / "cache")
        else:
            run(args.output_dir, args.offline)
    except (OSError, KeyError, ValueError) as error:
        print(f"Backtest failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
