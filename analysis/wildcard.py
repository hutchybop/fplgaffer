"""Build manual and live Wildcard reports with optional AI commentary."""

import json
import logging
from functools import partial
from io import StringIO

from ai import ai_advisor, ai_prompt
from config import constants, settings
from models import (
    lineup,
    live_wildcard,
    ratings,
    sort,
    wildcard_forecast,
    wildcard_optimizer,
)
from models.free_transfers import can_buy
from models.squad_snapshot import SquadSnapshot, format_sync_time
from utils import format_date, live_wildcard_report, print_output
from utils.report_sections import WILDCARD_TITLES

logger = logging.getLogger(__name__)
SEPARATOR = "=" * 60
AI_UNAVAILABLE = "AI explanation unavailable for this run."


def manual_report(bootstrap: dict, event: dict, budget: float) -> str:
    """Build a market-price squad using a user-supplied budget."""
    output = StringIO()
    write = partial(print, file=output)
    target = f"GW {event['id']}" if event else "Unavailable (no upcoming deadline)"
    write(f"Report details:\nTarget gameweek: {target}")
    write("Source: Manual Wildcard budget (no squad snapshot)")
    try:
        fixtures = settings.fetch_fixture_data()
    except settings.FPLDataError:
        fixtures = []
        write("Fixture data unavailable: using neutral fixture difficulty.")

    write(f"\n{SEPARATOR}\nWILDCARD MODE ({format_date.format_date_with_ordinal()})")
    write(f"{SEPARATOR}\nTotal Team Value: £{budget}m\n")
    sorted_players = _rated_players(bootstrap, fixtures)
    _write_tables(output, sorted_players)
    buyable = {p["id"]: p["team"] for p in bootstrap["elements"] if can_buy(p)}
    pool = {
        pos: [
            dict(p, team_id=buyable[p["id"]])
            for p in sorted_players[pos]
            if p["id"] in buyable
        ][:limit]
        for pos, limit in live_wildcard.POOL_LIMITS.items()
    }
    try:
        result = wildcard_optimizer.optimize_wildcard_squad(
            pool, budget, constants.WILDCARD_MIN_SPEND_GAP
        )
    except Exception as error:
        logger.warning("Manual Wildcard optimizer failed (%s)", type(error).__name__)
        result = {"valid": False, "errors": ["Wildcard optimizer unavailable."]}
    if result.get("valid"):
        _write_recommendations(output, result, budget)
    else:
        write(f"\n{SEPARATOR}\nAI Response\n{SEPARATOR}")
        write("Could not build a valid Wildcard squad.")
        write("\n".join(result.get("errors", [])))
    return output.getvalue()


def live_report(bootstrap: dict, event: dict, snapshot: SquadSnapshot) -> str:
    """Compare fixed squads using the legal live budget and remaining fixtures."""
    sales = live_wildcard.verify_finances(snapshot)
    target = event.get("id")
    deadline = event.get("deadline_time_epoch")
    if (
        type(target) is not int
        or not 1 <= target <= constants.FINAL_GAMEWEEK
        or not event.get("is_next")
        or type(deadline) is not int
        or snapshot.fetched_at >= deadline
        or snapshot.gameweek not in (None, target)
    ):
        raise live_wildcard.LiveWildcardUnavailable(
            "Could not verify an upcoming deadline for the live squad."
        )

    schedule = None
    fixtures = []
    forecast_notice = ""
    try:
        fixtures = settings.fetch_fixture_data()
        schedule = wildcard_forecast.season_schedule(target, bootstrap, fixtures)
    except (settings.FPLDataError, wildcard_forecast.ForecastUnavailable) as error:
        forecast_notice = f"Full-season comparison unavailable: {error}"
    sorted_players = _rated_players(bootstrap, fixtures)
    comparison = live_wildcard.compare_squads(
        snapshot, bootstrap, sorted_players, schedule, forecast_notice=forecast_notice
    )
    output = StringIO()
    money = live_wildcard_report.money
    total_sales = sum(sales.values())
    budget = snapshot.bank + total_sales
    final = constants.FINAL_GAMEWEEK
    horizon = f"GW {target}" if target == final else f"GW {target}–{final}"
    horizon_label = (
        "Horizon" if comparison.hold.points is not None else "Intended horizon"
    )
    print(
        "Report details:",
        f"Target gameweek: GW {target}",
        f"{horizon_label}: {horizon}",
        "Source: Live account (editable squad)",
        f"Snapshot retrieved: {format_sync_time(snapshot.fetched_at)}",
        f"Current bank: {money(snapshot.bank)}",
        f"Total selling prices: {money(total_sales)}",
        f"Rebuild budget: {money(budget)}",
        *comparison.notices,
        "",
        sep="\n",
        file=output,
    )
    live_wildcard_report.write_comparison(output, sales, bootstrap, comparison)
    print(f"WILDCARD MODE ({format_date.format_date_with_ordinal()})", file=output)
    _write_tables(output, sorted_players)
    if comparison.ratings:
        _write_recommendations(
            output, comparison.ratings.optimization, budget / 10, live=True
        )
    return output.getvalue()


def _rated_players(bootstrap: dict, fixtures: list) -> dict:
    players = settings.format_all_players(bootstrap, fixtures)
    if players:
        players = ratings.compute_ml_ratings(players, constants.WC_WEIGHTS, "wildcard")
    return sort.sort_players(players)


def _write_tables(output: StringIO, sorted_players: dict) -> None:
    for pos, limit in live_wildcard.POOL_LIMITS.items():
        print(f"\n{SEPARATOR}\n{WILDCARD_TITLES[pos]}\n{SEPARATOR}", file=output)
        print_output.print_players(sorted_players[pos][:limit], file=output)


def _write_recommendations(
    output: StringIO, result: dict, budget: float, *, live: bool = False
) -> None:
    squad = result["squad"]
    summary = _format_squad(squad, result["total_cost"], budget)
    diagnostics = wildcard_optimizer.format_optimizer_diagnostics(result, budget)
    if live:
        diagnostics += (
            "\nBudget usage values retained players at their selling prices. "
            "Individual prices are public market prices."
        )
    model = "not used"
    explanation = ""
    try:
        available, client = settings.ai_client()
        model = ai_advisor.model_label(available)
        if available and client is not None:
            explanation = ai_advisor.ai_fpl_helper(
                json.dumps(
                    _ai_payload(result, budget, live), ensure_ascii=False, indent=2
                ),
                ai_prompt.ai_wildcard_explain_prompt(),
                (
                    client.with_options(timeout=settings.AI_TIMEOUT, max_retries=0)
                    if live
                    else client
                ),
                True,
            )
            if not explanation or explanation.startswith("AI Error:"):
                explanation = AI_UNAVAILABLE
    except Exception as error:
        logger.warning("Wildcard AI explanation failed (%s)", type(error).__name__)
        explanation = AI_UNAVAILABLE
    print(f"\nAI Response\nAI Model: {model}", file=output)
    print(f"{summary}\n\nDiagnostics:\n{diagnostics}", file=output)
    if explanation:
        print(f"\nAI Notes:\n{explanation}", file=output)


def _ai_payload(result: dict, budget: float, live: bool) -> dict:
    return {
        "budget_limit": None if live else budget,
        "selected_squad": [
            {
                "id": p.get("id"),
                "name": p.get("web_name"),
                "team": p.get("team_name"),
                "pos": p.get("pos"),
                "cost": p.get("now_cost(m)"),
                "rating": p.get("rating"),
                "form": p.get("form"),
                "ep_next": p.get("ep_next"),
                "minutes": p.get("minutes"),
            }
            for p in result["squad"]
        ],
        "diagnostics": {
            "total_cost": None if live else result["total_cost"],
            "budget_left": None if live else result["budget_left"],
            "objective_score": result["objective_score"],
        },
        "top_excluded": result.get("top_excluded", []),
    }


def _format_squad(squad: list, total_cost: float, budget: float) -> str:
    lines = [f"Total cost: £{total_cost:.1f}m (Budget: £{budget:.1f}m)", "", "Squad:"]
    for position, expected in lineup.SQUAD_COUNTS.items():
        players = sorted(
            (p for p in squad if p["pos"] == position),
            key=lambda p: p.get("rating", 0),
            reverse=True,
        )
        for index, player in enumerate(players, start=1):
            rating = player.get("rating", 0.0)
            cost = player.get("now_cost(m)")
            price = f"£{cost}m" if cost is not None else "market price unavailable"
            lines.append(
                f"{position}({index}/{expected}) {player.get('web_name', '')} "
                f"({player.get('team_name', '')}, {price}, {rating:.2f})"
            )
    return "\n".join(lines)
