"""Build a weekly report from either a public or an editable squad snapshot."""

import json
import logging
from functools import partial
from io import StringIO
from typing import Optional

from ai import (
    ai_advisor,
    ai_prompt,
    chip_explanation,
    free_transfer_advice,
    live_commentary,
    paid_transfer_advice,
)
from config import constants, settings
from models import (
    chip_advice,
    free_transfers,
    lineup,
    ratings,
    replacements,
    sort,
    wildcard_forecast,
)
from models.squad_snapshot import SquadSnapshot, format_sync_time
from utils import (
    chip_report,
    format_date,
    free_transfer_report,
    lineup_report,
    print_output,
)
from utils.report_sections import PUBLIC_REPORT_SOURCE

logger = logging.getLogger(__name__)
SEPARATOR = "=" * 60


def build_report(
    snapshot: SquadSnapshot, bootstrap: dict, target_event: dict, num_replacements: int
) -> str:
    """Assess the baseline XI and write only the comparisons this source supports."""
    output = StringIO()
    write = partial(print, file=output)
    target_gw = target_event["id"]
    live = snapshot.source == "live"
    write("Report details:")
    write(f"Target gameweek: GW {target_gw}")
    if live:
        bank = (
            f"£{snapshot.bank / 10:.1f}m" if snapshot.bank is not None else "Unknown"
        )
        remaining = free_transfers.free_allowance(snapshot, target_event).remaining
        allowance = remaining if remaining is not None else "Unknown"
        write("Source: Live account (editable squad)")
        write(f"Bank: {bank}")
        write(f"Free Transfers: {allowance}")
    else:
        write(PUBLIC_REPORT_SOURCE)
        write(f"Snapshot gameweek: GW {snapshot.gameweek}")
        write(f"Snapshot retrieved: {format_sync_time(snapshot.fetched_at)}")

    try:
        fixtures = settings.fetch_fixture_data()
    except settings.FPLDataError:
        fixtures = []
        write("Fixture data unavailable: using projections without fixture counts.")
    write()
    elements = bootstrap["elements"]
    confirm_blanks = wildcard_forecast.complete_fixture_inventory(
        {club["id"] for club in bootstrap["teams"]}, fixtures
    ) and all(fixture.get("event") is not None for fixture in fixtures)
    players = settings.format_all_players(
        bootstrap, fixtures, owned_ids=snapshot.player_ids
    )
    if players:
        players = ratings.compute_ml_ratings(
            players, constants.TRANSFER_WEIGHTS, "transfer"
        )
    sorted_players = sort.sort_players(players)
    sorted_current = sort.sort_current_team(sorted_players, snapshot.player_ids)

    baseline = None
    unavailable_reason = ""
    try:
        baseline = lineup.recommend_lineup(
            snapshot.player_ids,
            elements,
            target_event,
            fixtures,
            confirm_blanks=confirm_blanks,
        )
    except lineup.LineupUnavailable as error:
        unavailable_reason = str(error)
    if live:
        lineup_report.write_lineup(
            output, baseline, unavailable_reason, {p["id"]: p for p in sorted_current}
        )
        _write_live_comparisons(
            output,
            snapshot,
            baseline,
            bootstrap,
            target_event,
            fixtures,
            confirm_blanks,
        )

    write(f"\n{SEPARATOR}\nTRANSFER MODE ({format_date.format_date_with_ordinal()})")
    write(f"{SEPARATOR}\n\n{SEPARATOR}\nFPL TEAM ASSESSMENT\n{SEPARATOR}")
    write("Players sorted by performance score (lowest to highest)")
    print_output.print_players(sorted_current, file=output)

    starter_ids = set(baseline.starter_ids) if baseline else set()
    starters = [p for p in sorted_current if p["id"] in starter_ids]
    sale_prices = {pick.player_id: pick.selling_price for pick in snapshot.picks}
    checks = _replacement_checks(
        snapshot, sorted_players, starters[:num_replacements], elements, sale_prices
    )
    if checks:
        write(f"\n{SEPARATOR}\nREPLACEMENT SUGGESTIONS FOR {len(checks)} STARTERS")
        write(SEPARATOR)
    for player, candidates, note in checks:
        cost = player["now_cost(m)"]
        price = f"£{cost}m" if cost is not None else "market price unavailable"
        write(
            f"\n{SEPARATOR}\nREPLACEMENT OPTIONS FOR: {player['web_name']} - "
            f"{player['team_name']} ({player['pos']}, {price}, "
            f"Rating: {player['rating']})\n{SEPARATOR}"
        )
        if candidates:
            print_output.print_players(candidates, file=output)
            print_output.print_replacement_impact(
                player, candidates, selling_price=sale_prices[player["id"]], file=output
            )
        else:
            write(f"Affordability: {note}")

    if not live:
        write(f"\n{SEPARATOR}\nAI Response\n{SEPARATOR}")
        model, explanation = _public_commentary(
            checks, num_replacements, unavailable_reason
        )
        write(f"AI Model: {model}\n{explanation}")
    return output.getvalue()


def _write_live_comparisons(
    output: StringIO,
    snapshot: SquadSnapshot,
    baseline: Optional[lineup.LineupRecommendation],
    bootstrap: dict,
    target: dict,
    fixtures: list,
    confirm_blanks: bool,
) -> None:
    write = partial(print, file=output)
    week = target["id"]
    elements = bootstrap["elements"]
    names = {p["id"]: p.get("web_name") or f"Player {p['id']}" for p in elements}
    plan = paid = None
    if baseline:
        plan, paid = free_transfers.plan_weekly_transfers(
            snapshot,
            baseline,
            elements,
            target,
            fixtures,
            confirm_blanks=confirm_blanks,
        )
        if plan.allowance.remaining is None:
            write(free_transfer_report.TITLE, plan.allowance.note, "", sep="\n")
        else:
            explanation = (
                free_transfer_advice.explain(plan, week, names)
                if plan.allowance.remaining
                else None
            )
            free_transfer_report.write_comparison(
                output, plan, week, names, explanation
            )
        if paid is not None:
            hit_explanation = (
                paid_transfer_advice.explain(paid, week, names)
                if paid.options
                else None
            )
            free_transfer_report.write_paid_comparison(
                output, paid, names, hit_explanation
            )
    else:
        explanation = live_commentary.Commentary(
            failure=live_commentary.NO_DATA
        ).render("The transfer comparison needs a projected starting XI.")
        if free_transfers.free_allowance(snapshot, target).remaining == 0:
            free_transfer_report.write_no_free_transfers(output, week)
        else:
            write(free_transfer_report.TITLE, explanation, "", sep="\n")
        write(free_transfer_report.PAID_TITLE, explanation, "", sep="\n")

    chips = chip_advice.assess_chips(
        snapshot,
        target,
        bootstrap["events"],
        elements,
        tuple(fixtures),
        baseline,
        plan,
        paid,
        confirm_blanks=confirm_blanks,
    )
    chip_report.write_chips(
        output,
        chips,
        names,
        chip_explanation.explain(chips),
        squad_ids=snapshot.player_ids,
        captain_id=baseline.captain_id if baseline else None,
    )


def _replacement_checks(
    snapshot: SquadSnapshot,
    sorted_players: dict,
    starters: list,
    elements: list,
    sale_prices: dict,
) -> list:
    owned = set(snapshot.player_ids)
    clubs = {
        p["id"]: p["team"]
        for p in elements
        if type(p.get("team")) is int and p["team"] > 0
    }
    buyable = {p["id"] for p in elements if free_transfers.can_buy(p)}
    checks = []
    live = snapshot.source == "live"
    for player in starters:
        market_price = player["now_cost(m)"]
        if live:
            proceeds = sale_prices[player["id"]]
        else:
            proceeds = round(market_price * 10) if market_price is not None else None
        retained = owned - {player["id"]}
        if snapshot.bank is None:
            checks.append((player, [], "Bank unavailable; affordability not checked."))
        elif proceeds is None:
            price_type = "Sale" if live else "Market"
            note = f"{price_type} price unavailable; affordability not checked."
            checks.append((player, [], note))
        elif not retained <= clubs.keys():
            checks.append((player, [], "Club data unavailable; legality not checked."))
        else:
            position = player["pos"]
            legal_candidates = {
                position: [
                    candidate
                    for candidate in sorted_players[position]
                    if candidate["id"] in buyable
                    and candidate["id"] not in owned
                    and free_transfers.legal_clubs(retained | {candidate["id"]}, clubs)
                ]
            }
            candidates = replacements.find_affordable_replacements(
                player, snapshot.bank + proceeds, legal_candidates, owned
            )
            checks.append(
                (player, candidates, "No suitable replacements within budget.")
            )
    return checks


def _compact_player(player: dict) -> dict:
    fields = (
        "id",
        "web_name",
        "team_name",
        "pos",
        "now_cost(m)",
        "rating",
        "form",
        "ep_next",
        "minutes",
        "total_points",
        "expected_goals",
        "expected_assists",
        "expected_goal_involvements",
        "team_fix_dif",
        "chance_of_playing_next_round",
        "status",
        "news",
    )
    return {field: player.get(field) for field in fields}


def _public_commentary(
    checks: list, num_replacements: int, unavailable_reason: str
) -> tuple[str, str]:
    # Keep the existing public AI summary when zero replacements were requested.
    if not checks and num_replacements:
        return "not used", f"No replacement options to explain. {unavailable_reason}"
    payload = {
        "transfer_pool_size": len(checks),
        "options": {
            player["web_name"]: {
                "current": _compact_player(player),
                "candidates": [_compact_player(p) for p in candidates],
            }
            for player, candidates, _ in checks
        },
    }
    model = "not used"
    try:
        available, client = settings.ai_client()
        model = ai_advisor.model_label(available)
        selection = ai_advisor.ai_fpl_helper(
            json.dumps(payload, ensure_ascii=False, indent=2),
            ai_prompt.ai_transfer_prompt(),
            client,
            available,
        )
    except Exception as error:
        logger.warning("Transfer AI explanation failed (%s)", type(error).__name__)
        return model, "AI Error: Analysis explanation unavailable."
    if not available:
        return model, "AI features disabled — No API key found in .env."
    if selection.startswith("AI Error:"):
        return model, "AI Error: Analysis explanation unavailable."
    return model, _validated_selection(selection, checks)


def _validated_selection(selection: str, checks: list) -> str:
    try:
        pair = json.loads(selection)
    except (ValueError, TypeError, RecursionError):
        pair = None
    if (
        isinstance(pair, dict)
        and pair.keys() == {"out", "in", "reason"}
        and type(pair["out"]) is int
        and type(pair["in"]) is int
        and isinstance(pair["reason"], str)
    ):
        reason = " ".join(pair["reason"].split())
        if reason:
            for player, candidates, _ in checks:
                for candidate in candidates:
                    if (player["id"], candidate["id"]) == (pair["out"], pair["in"]):
                        return (
                            f"AI Recommendation: {player['web_name']} → "
                            f"{candidate['web_name']}\nReason: {reason}"
                        )
    return "No validated AI pick for the hypothetical replacements."
