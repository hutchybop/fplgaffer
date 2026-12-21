import json
import os
import re
import time
from functools import partial
from io import StringIO
from typing import Optional

import requests
from dotenv import load_dotenv
from flask import (
    Flask,
    Response,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

load_dotenv()

from ai import (
    ai_advisor,
    ai_prompt,
    chip_explanation,
    free_transfer_advice,
    live_commentary,
    paid_transfer_advice,
    wildcard_validator,
)
from config import constants, settings
from config.account_views import account_card, init_account, private_account_response
from config.fpl_account import AccountAccessError, AccountError
from models import (
    chip_advice,
    free_transfers,
    lineup,
    live_wildcard,
    ratings,
    replacements,
    sort,
    wildcard_forecast,
    wildcard_optimizer,
)
from models.squad_snapshot import SquadSnapshot, format_sync_time
from utils import (
    chip_report,
    file_handlers,
    format_date,
    free_transfer_report,
    lineup_report,
    live_wildcard_report,
    print_output,
)

app = Flask(__name__)
configured_secret = os.getenv("SECRET_KEY", "").strip()
app.secret_key = configured_secret or "fpl-gaffer-secret-key"
init_account(app, configured_secret)
NAV_DEADLINE_CACHE_TTL = 300
PUBLIC_REPORT_SOURCE = "Source: Public Team ID (deadline picks)"
_nav_deadline_cache = {
    "timestamp": 0,
    "data": {"nav_next_gw": None, "nav_deadline": None},
}


@app.route("/health")
def health():
    return {"status": "ok", "service": "fplgaffer"}, 200


def get_reports():
    """Get list of reports sorted by modification time (newest first)"""
    reports = []
    folder = "reports"
    if os.path.exists(folder):
        for f in os.listdir(folder):
            if f.endswith(".txt"):
                path = os.path.join(folder, f)
                reports.append(
                    {
                        "filename": f,
                        "name": format_report_name(f),
                        "modified": os.path.getmtime(path),
                    }
                )
    reports.sort(key=lambda x: x["modified"], reverse=True)
    return reports


def format_report_name(filename):
    """Format report filename into a readable label for the web app."""
    transfer_match = re.match(r"^GW_(\d+)_report(?:_(\d+))?\.txt$", filename)
    if transfer_match:
        gw = transfer_match.group(1)
        run = transfer_match.group(2)
        return (
            f"Transfer Report - GW {gw} (Run {run})"
            if run
            else f"Transfer Report - GW {gw}"
        )

    live_match = re.fullmatch(
        r"Live_Wildcard_GW_(\d+)_report(?:_(\d+))?\.txt", filename
    )
    if live_match:
        gw, run = live_match.groups()
        name = f"Live Wildcard Report - GW {gw}"
        return f"{name} (Run {run})" if run else name

    wildcard_match = re.match(r"^Wildcard_report(?:_(\d+))?\.txt$", filename)
    if wildcard_match:
        run = wildcard_match.group(1)
        return f"Wildcard Report (Run {run})" if run else "Wildcard Report"

    return filename.replace("_", " ").replace(".txt", "")


def run_analysis(
    mode: str,
    team_id: Optional[str] = None,
    num_replacements: int = 4,
    team_cost: float = 100,
    *,
    source: str = "public",
) -> str:
    """Run analysis, persisting the finished report and returning its filename."""
    bootstrap_data = settings.fetch_bootstrap_data()
    if mode == "wildcard" and source == "live":
        return _run_live_wildcard(bootstrap_data)
    gw_current = settings.get_current_gameweek(bootstrap_data)
    next_event = settings.get_next_gameweek_event(bootstrap_data)
    target_gw = next_event.get("id", gw_current + 1)

    snapshot = None
    if mode == "transfer":
        snapshot = _load_snapshot(source, team_id, gw_current)
        weights = constants.TRANSFER_WEIGHTS
        base_name = f"GW_{target_gw}_report"
    else:
        weights, base_name = constants.WC_WEIGHTS, "Wildcard_report"
    use_live_account = snapshot is not None and snapshot.source == "live"

    output = StringIO()
    write = partial(print, file=output)
    write("Report details:")
    write(f"Target gameweek: GW {target_gw}")
    if snapshot is None:
        write("Source: Manual Wildcard budget (no squad snapshot)")
    else:
        _write_snapshot_details(snapshot, next_event, output)
    write()

    fixtures = settings.fetch_fixture_data()
    players = settings.format_all_players(bootstrap_data, fixtures)
    if players:
        players = ratings.compute_ml_ratings(players, weights, mode)
    sorted_players = sort.sort_players(players)
    checks = []

    if snapshot is not None:
        sorted_current = sort.sort_current_team(sorted_players, snapshot.player_ids)
        baseline = None
        unavailable_reason = ""
        try:
            baseline = lineup.recommend_lineup(
                snapshot.player_ids,
                bootstrap_data["elements"],
                next_event if next_event in bootstrap_data["events"] else {},
                fixtures,
            )
        except lineup.LineupUnavailable as error:
            unavailable_reason = str(error)
        elements = bootstrap_data["elements"]
        if use_live_account:
            lineup_report.write_lineup(output, baseline, unavailable_reason)
            names = {
                player["id"]: player.get("web_name") or f"Player {player['id']}"
                for player in elements
            }
            plan = paid = None
            if baseline:
                plan, paid = free_transfers.plan_weekly_transfers(
                    snapshot, baseline, elements, next_event, fixtures
                )
                if plan.allowance.remaining is None:
                    write(free_transfer_report.TITLE, plan.allowance.note, "", sep="\n")
                else:
                    explanation = (
                        free_transfer_advice.explain(plan, target_gw, names)
                        if plan.allowance.remaining
                        else None
                    )
                    free_transfer_report.write_comparison(
                        output, plan, target_gw, names, explanation
                    )
                if paid is not None:
                    hit_explanation = (
                        paid_transfer_advice.explain(paid, target_gw, names)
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
                if free_transfers.free_allowance(snapshot, next_event).remaining == 0:
                    free_transfer_report.write_no_free_transfers(output, target_gw)
                else:
                    write(free_transfer_report.TITLE, explanation, "", sep="\n")
                write(free_transfer_report.PAID_TITLE, explanation, "", sep="\n")
            chips = chip_advice.assess_chips(
                snapshot,
                next_event,
                bootstrap_data["events"],
                elements,
                tuple(fixtures),
                baseline,
                plan,
                paid,
            )
            chip_report.write_chips(
                output,
                chips,
                names,
                chip_explanation.explain(chips),
                squad_ids=snapshot.player_ids,
                captain_id=baseline.captain_id if baseline else None,
            )

        write(f"\n{'=' * 60}")
        write(f"TRANSFER MODE ({format_date.format_date_with_ordinal()})")
        write(f"{'=' * 60}")
        write(f"\n{'=' * 60}")
        write("FPL TEAM ASSESSMENT")
        write(f"{'=' * 60}")
        write("Players sorted by performance score (lowest to highest)")
        print_output.print_players(sorted_current, file=output)

        starter_ids = set(baseline.starter_ids) if baseline else set()
        starters_by_rating = [p for p in sorted_current if p["id"] in starter_ids]
        checks = _replacement_checks(
            snapshot, sorted_players, starters_by_rating[:num_replacements], elements
        )
        if checks:
            sale_prices = {
                pick.player_id: pick.selling_price for pick in snapshot.picks
            }
            write(f"\n{'=' * 60}")
            write(f"REPLACEMENT SUGGESTIONS FOR {len(checks)} STARTERS")
            write(f"{'=' * 60}")
            for player, candidates, note in checks:
                player_name = player.get("web_name", "")
                player_pos = player.get("pos", "")
                player_cost = player.get("now_cost(m)", "")
                player_rating = player.get("rating", "")
                player_team = player.get("team_name", "")
                write(f"\n{'=' * 60}")
                write(
                    f"REPLACEMENT OPTIONS FOR: {player_name} - {player_team} "
                    f"({player_pos}, £{player_cost}m, Rating: {player_rating})"
                )
                write(f"{'=' * 60}")
                if candidates:
                    print_output.print_players(candidates, file=output)
                    print_output.print_replacement_impact(
                        player,
                        candidates,
                        selling_price=sale_prices[player["id"]],
                        file=output,
                    )
                else:
                    write(f"Affordability: {note}")
    else:
        write(f"\n{'=' * 60}")
        write(f"WILDCARD MODE ({format_date.format_date_with_ordinal()})")
        write(f"{'=' * 60}")
        write(f"Total Team Value: £{team_cost}m\n")

        wildcard_trimmed = _write_wildcard_tables(output, sorted_players)

    if not use_live_account:
        write(f"\n{'=' * 60}")
        write("AI Response")
        write(f"{'=' * 60}")

    ai_response = ""
    ai_model_label = "not used"
    # Keep the existing public AI summary when zero replacements were requested.
    explain_transfers = bool(checks) or num_replacements == 0

    try:
        if not use_live_account and (mode != "transfer" or explain_transfers):
            api_available, client = settings.ai_client()
            ai_model_label = get_ai_model_label(api_available)
        if mode == "transfer" and not use_live_account:
            if explain_transfers:
                selection = ai_advisor.ai_fpl_helper(
                    process_transfers(checks),
                    ai_prompt.ai_transfer_prompt(),
                    client,
                    api_available,
                )
                ai_response = (
                    _public_ai_selection(selection, checks)
                    if api_available
                    else "AI features disabled — No API key found in .env."
                )
            else:
                ai_response = f"No replacement options to explain. {unavailable_reason}"
        elif mode == "wildcard":
            optimization = wildcard_optimizer.optimize_wildcard_squad(
                wildcard_trimmed,
                team_cost,
                constants.WILDCARD_MIN_SPEND_GAP,
            )

            if not optimization.get("valid"):
                joined_errors = "\n".join(optimization.get("errors", []))
                ai_response = (
                    "AI Error: Could not build a valid wildcard squad with optimizer.\n"
                    f"{joined_errors}"
                )
            else:
                ai_response = _wildcard_recommendations(
                    optimization, team_cost, client if api_available else None
                )
    except Exception:
        ai_response = "AI Error: Analysis explanation unavailable."

    if ai_response.startswith("AI Error:") and mode == "transfer":
        ai_response = "AI Error: Analysis explanation unavailable."
    if ai_response:
        write(f"AI Model: {ai_model_label}")
        write(ai_response)

    return _save_report(base_name, output)


def _write_wildcard_tables(output: StringIO, sorted_players: dict) -> dict:
    """Write the same top-player tables for manual-budget and live reports."""
    titles = {
        "GKP": "GOALKEEPERS",
        "DEF": "DEFENDERS",
        "MID": "MIDFIELDERS",
        "FWD": "FORWARDS",
    }
    trimmed = {}
    for pos, limit in live_wildcard.POOL_LIMITS.items():
        trimmed[pos] = sorted_players[pos][:limit]
        print(f"\n{'=' * 60}\nTOP {titles[pos]}\n{'=' * 60}", file=output)
        print_output.print_players(trimmed[pos], file=output)
    return trimmed


def _wildcard_recommendations(
    optimization: dict, budget: float, client, *, live: bool = False
) -> str:
    """Render the selected squad and use the same explanation for both modes."""
    squad = optimization["squad"]
    base_output = wildcard_validator.format_validated_wildcard_response(
        squad, optimization["total_cost"], budget
    )
    diagnostics = wildcard_optimizer.format_optimizer_diagnostics(optimization, budget)
    if live:
        diagnostics += (
            "\nBudget usage values retained players at their selling prices. "
            "Individual prices are public market prices."
        )
    output = f"{base_output}\n\nDiagnostics:\n{diagnostics}"
    if client is None:
        return output

    payload = {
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
            for p in squad
        ],
        "diagnostics": {
            "total_cost": None if live else optimization["total_cost"],
            "budget_left": None if live else optimization["budget_left"],
            "objective_score": optimization["objective_score"],
        },
        "top_excluded": optimization.get("top_excluded", []),
    }
    try:
        explanation = ai_advisor.ai_fpl_helper(
            json.dumps(payload, ensure_ascii=False, indent=2),
            ai_prompt.ai_wildcard_explain_prompt(),
            client.with_options(timeout=8.0, max_retries=0) if live else client,
            True,
        )
    except Exception:
        explanation = ""
    if not explanation or explanation.startswith("AI Error:"):
        explanation = "AI explanation unavailable for this run."
    return f"{output}\n\nAI Notes:\n{explanation}"


def _write_live_wildcard_recommendations(
    output: StringIO, optimization: dict, budget: float
) -> None:
    model = "not used"
    client = None
    try:
        available, configured_client = settings.ai_client()
        model = get_ai_model_label(available)
        client = configured_client if available else None
    except Exception:
        pass
    print("\nAI Response", f"AI Model: {model}", sep="\n", file=output)
    print(
        _wildcard_recommendations(optimization, budget, client, live=True), file=output
    )


def _run_live_wildcard(bootstrap: dict) -> str:
    """Use a fresh editable snapshot and never fall back to a public squad."""
    snapshot = _load_snapshot("live", None, 0)
    sales = live_wildcard.verify_finances(snapshot)
    upcoming = [event for event in bootstrap["events"] if event.get("is_next")]
    event = upcoming[0] if len(upcoming) == 1 else {}
    target = event.get("id")
    deadline = event.get("deadline_time_epoch")
    if (
        type(target) is not int
        or not 1 <= target <= wildcard_forecast.FINAL_GAMEWEEK
        or event.get("is_current")
        or event.get("finished")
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
        if not isinstance(fixtures, list) or not all(
            isinstance(f, dict) for f in fixtures
        ):
            fixtures = []
        schedule = wildcard_forecast.season_schedule(target, bootstrap, fixtures)
    except (requests.RequestException, wildcard_forecast.ForecastUnavailable) as error:
        reason = (
            str(error)
            if isinstance(error, wildcard_forecast.ForecastUnavailable)
            else "Could not retrieve FPL's fixtures."
        )
        forecast_notice = f"Full-season comparison unavailable: {reason}"
    # The ratings formatter expects fixture difficulty and kickoff fields.
    rating_fixtures = [
        f
        for f in fixtures
        if {
            "team_h",
            "team_a",
            "finished",
            "kickoff_time",
            "team_h_difficulty",
            "team_a_difficulty",
        }
        <= f.keys()
        and all(
            type(f[key]) is int for key in ("team_h_difficulty", "team_a_difficulty")
        )
    ]
    players = [
        p
        for p in settings.format_all_players(bootstrap, rating_fixtures)
        if type(p["now_cost"]) is int and p["now_cost"] > 0
    ]
    if players:
        players = ratings.compute_ml_ratings(players, constants.WC_WEIGHTS, "wildcard")
    sorted_players = sort.sort_players(players)
    comparison = live_wildcard.compare_squads(
        snapshot, bootstrap, sorted_players, schedule, forecast_notice=forecast_notice
    )
    output = StringIO()
    money = live_wildcard_report.money
    total_sales = sum(sales.values())
    budget = snapshot.bank + total_sales
    final = wildcard_forecast.FINAL_GAMEWEEK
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
    _write_wildcard_tables(output, sorted_players)
    if comparison.ratings:
        _write_live_wildcard_recommendations(
            output, comparison.ratings.optimization, budget / 10
        )
    return _save_report(f"Live_Wildcard_GW_{target}_report", output)


def _save_report(base_name: str, output: StringIO) -> str:
    """Publish a new report without overwriting an earlier run."""
    while True:
        filename = file_handlers.get_unique_filename(base_name)
        try:
            with open(filename, "x", encoding="utf-8") as report:
                report.write(output.getvalue())
        except FileExistsError:
            continue
        return os.path.basename(filename)


def _load_snapshot(source: str, team_id: Optional[str], gameweek: int) -> SquadSnapshot:
    """Resolve the requested source without falling back to another one."""
    if source == "live":
        account = app.extensions.get("fpl_account")
        if account is None:
            raise AccountAccessError("Live account is unavailable. Use public picks.")
        return account.live_snapshot()

    entry_id = (team_id or constants.TEAM_ID or "").strip()
    if not re.fullmatch(r"[0-9]{1,16}", entry_id) or not 0 < int(entry_id) < 2**53:
        raise settings.PublicSquadError("Enter a valid Public Team ID.")
    return settings.fetch_public_snapshot(int(entry_id), gameweek)


def _write_snapshot_details(
    snapshot: SquadSnapshot, target_event: dict, output: StringIO
) -> None:
    """Write the live transfer summary or the public snapshot details."""
    if snapshot.source != "live":
        print(PUBLIC_REPORT_SOURCE, file=output)
        print(
            f"Snapshot retrieved: {format_sync_time(snapshot.fetched_at)}", file=output
        )
        return

    bank = f"£{snapshot.bank / 10:.1f}m" if snapshot.bank is not None else "Unknown"
    print("Source: Live account (editable squad)", file=output)
    print(f"Bank: {bank}", file=output)
    remaining = free_transfers.free_allowance(snapshot, target_event).remaining
    count = remaining if remaining is not None else "Unknown"
    print(f"Free Transfers: {count}", file=output)


def _replacement_checks(
    snapshot: SquadSnapshot,
    sorted_players: dict,
    selected_players: list,
    elements: list,
) -> list:
    """Calculate local single-player options once for the report."""
    sale_prices = {pick.player_id: pick.selling_price for pick in snapshot.picks}
    owned = set(snapshot.player_ids)
    clubs = {
        player["id"]: player["team"]
        for player in elements
        if type(player.get("team")) is int and player["team"] > 0
    }
    buyable = {player["id"] for player in elements if free_transfers.can_buy(player)}
    checks = []
    for player in selected_players:
        proceeds = (
            sale_prices[player["id"]]
            if snapshot.source == "live"
            else round(player["now_cost(m)"] * 10)
        )
        if snapshot.bank is None:
            checks.append((player, [], "Bank unavailable; affordability not checked."))
        elif proceeds is None:
            checks.append(
                (player, [], "Sale price unavailable; affordability not checked.")
            )
        elif not (owned - {player["id"]}) <= clubs.keys():
            checks.append((player, [], "Club data unavailable; legality not checked."))
        else:
            position = player["pos"]
            retained = owned - {player["id"]}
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


@app.context_processor
def inject_next_deadline():
    """Inject next gameweek and transfer deadline into all templates."""
    now = time.time()
    if now - _nav_deadline_cache["timestamp"] < NAV_DEADLINE_CACHE_TTL:
        return _nav_deadline_cache["data"]

    try:
        bootstrap_data = settings.fetch_bootstrap_data()
        next_event = settings.get_next_gameweek_event(bootstrap_data)
        next_gw = next_event.get("id")
        deadline = format_date.format_uk_deadline(next_event.get("deadline_time"))
        data = {
            "nav_next_gw": next_gw,
            "nav_deadline": deadline,
        }
        _nav_deadline_cache["timestamp"] = now
        _nav_deadline_cache["data"] = data
        return data
    except Exception:
        data = {
            "nav_next_gw": None,
            "nav_deadline": None,
        }
        _nav_deadline_cache["timestamp"] = now
        _nav_deadline_cache["data"] = data
        return data


def _compact_transfer_player(player):
    """Return a reduced player payload for transfer AI analysis."""
    return {
        "id": player.get("id"),
        "web_name": player.get("web_name"),
        "team_name": player.get("team_name"),
        "pos": player.get("pos"),
        "now_cost(m)": player.get("now_cost(m)"),
        "rating": player.get("rating"),
        "form": player.get("form"),
        "ep_next": player.get("ep_next"),
        "minutes": player.get("minutes"),
        "total_points": player.get("total_points"),
        "expected_goals": player.get("expected_goals"),
        "expected_assists": player.get("expected_assists"),
        "expected_goal_involvements": player.get("expected_goal_involvements"),
        "team_fix_dif": player.get("team_fix_dif"),
        "chance_of_playing_next_round": player.get("chance_of_playing_next_round"),
        "status": player.get("status"),
        "news": player.get("news"),
    }


def get_ai_model_label(api_key_available):
    if not api_key_available:
        return "disabled (no API key)"
    model = (constants.AI_MODEL or "").strip()
    return model if model else "unconfigured"


def process_transfers(checks: list) -> str:
    """Build the public AI prompt from assessed options and public player stats."""
    transfers_full = {
        "transfer_pool_size": len(checks),
        "options": {},
    }

    for player, candidates, _ in checks:
        transfers_full["options"][player.get("web_name", "")] = {
            "current": _compact_transfer_player(player),
            "candidates": [
                _compact_transfer_player(candidate) for candidate in candidates
            ],
        }

    return json.dumps(transfers_full, ensure_ascii=False, indent=2)


def _public_ai_selection(selection: str, checks: list) -> str:
    """Render the explanation only for a validated replacement pair."""
    try:
        pair = json.loads(selection)
    except (ValueError, TypeError):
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


def parse_report_content(content):
    """Parse report text content into structured data for display"""
    lines = content.split("\n")
    sections = []

    # Detect mode
    is_wildcard = any(line.strip().startswith("WILDCARD MODE") for line in lines)

    if is_wildcard:
        # Wildcard mode parsing
        table_content, _, ai_response = content.partition("\nAI Response\n")
        current_section = {"title": "", "tables": []}
        table_data = []
        headers = []
        in_table = False

        for line in table_content.splitlines():
            line_stripped = line.strip()

            if not line_stripped or "+" in line_stripped:
                continue

            # Top players sections
            if any(
                x in line_stripped
                for x in [
                    "TOP GOALKEEPERS",
                    "TOP DEFENDERS",
                    "TOP MIDFIELDERS",
                    "TOP FORWARDS",
                ]
            ):
                if table_data and headers:
                    current_section["tables"].append(
                        {"headers": headers, "rows": table_data}
                    )
                    sections.append(current_section)
                current_section = {"title": line_stripped, "tables": []}
                table_data = []
                headers = []
                in_table = False
            # Parse table rows
            elif "|" in line_stripped:
                parts = [p.strip() for p in line_stripped.split("|") if p.strip()]
                if parts and len(parts) > 1:
                    if "Name" in parts:
                        headers = parts
                        in_table = True
                    elif in_table:
                        table_data.append(parts)

        # Add last section
        if table_data and headers:
            current_section["tables"].append({"headers": headers, "rows": table_data})
        if current_section["tables"]:
            sections.append(current_section)
        separator = "=" * 60 + "\n"
        if ai_response.startswith(separator):
            ai_response = ai_response[len(separator) :]
        if ai_response.strip():
            sections.append(
                {"title": "AI Recommendations", "ai_response": ai_response.strip()}
            )

    else:
        # Transfer mode parsing (original logic)
        current_team = {"title": "My Team", "tables": [], "replacements": []}
        ai_response = ""

        in_current_team = False
        in_ai_section = False
        current_replacement = None
        table_data = []
        headers = []

        for line in lines:
            line_stripped = line.strip()

            if in_ai_section:
                ai_response += line_stripped + "\n"
                continue

            if not line_stripped or "+" in line_stripped:
                continue

            if "TRANSFER MODE" in line_stripped:
                in_current_team = True
                in_ai_section = False
            elif "FPL TEAM ASSESSMENT" in line_stripped:
                in_current_team = True
                in_ai_section = False
                table_data = []
                headers = []
            elif "REPLACEMENT SUGGESTIONS" in line_stripped:
                if table_data and headers:
                    current_team["tables"].append(
                        {"headers": headers, "rows": table_data}
                    )
                    table_data = []
                    headers = []
                in_current_team = False
            elif "REPLACEMENT OPTIONS FOR" in line_stripped:
                if current_replacement:
                    sections.append(current_replacement)

                player_name = line_stripped.replace(
                    "REPLACEMENT OPTIONS FOR:", ""
                ).strip()
                current_replacement = {
                    "title": f"Replace: {player_name}",
                    "tables": [],
                    "recommendations": "",
                    "type": "replacement",
                }
                table_data = []
                headers = []
                in_ai_section = False
            elif "AI Response" in line_stripped:
                if in_current_team and table_data and headers:
                    current_team["tables"].append(
                        {"headers": headers, "rows": table_data}
                    )
                if current_replacement:
                    sections.append(current_replacement)
                    current_replacement = None
                in_ai_section = True
                in_current_team = False
            elif "|" in line_stripped:
                parts = [p.strip() for p in line_stripped.split("|") if p.strip()]
                if parts and len(parts) > 1:
                    if "Name" in parts:
                        headers = parts
                    elif current_replacement is not None:
                        if not current_replacement["tables"]:
                            current_replacement["tables"].append(
                                {"headers": headers, "rows": []}
                            )
                        current_replacement["tables"][0]["rows"].append(parts)
                    elif in_current_team:
                        table_data.append(parts)
            elif current_replacement and line_stripped.startswith("Affordability: "):
                current_replacement["note"] = line_stripped.split(": ", 1)[1]
            elif (
                line_stripped
                and len(line_stripped) > 2
                and line_stripped[0].isdigit()
                and "." in line_stripped[:3]
            ):
                if current_replacement:
                    current_replacement["recommendations"] += line_stripped + "\n"

        if in_current_team and table_data and headers:
            current_team["tables"].append({"headers": headers, "rows": table_data})
        if current_team.get("tables"):
            sections.insert(0, current_team)

        if current_replacement:
            sections.append(current_replacement)

    # Add AI response for transfer mode
    if not is_wildcard:
        ai_clean = "\n".join(
            line
            for line in ai_response.strip().split("\n")
            if not line.strip().startswith("=")
        )
        if ai_clean.strip():
            sections.append(
                {
                    "title": "AI Recommendations",
                    "tables": [],
                    "ai_response": ai_clean.strip(),
                }
            )

    # Handle case where report has no sections
    if not sections:
        sections = [{"title": "Report", "tables": [], "ai_response": content}]

    return sections


@app.route("/")
def index() -> Response:
    return _render_home()


def _render_home(
    *,
    live_error: Optional[str] = None,
    team_id: str = "",
    num_replacements: int = 4,
    mode: str = "transfer",
) -> Response:
    """Render the usual form or an explicit public retry after a live failure."""
    account = account_card()
    response = app.make_response(
        render_template(
            "index.html",
            reports=get_reports(),
            account=account,
            live_error=live_error,
            team_id=team_id,
            num_replacements=num_replacements,
            mode=mode,
        )
    )
    return private_account_response(response) if account["enabled"] else response


@app.route("/favicon.ico")
def favicon():
    return redirect(url_for("static", filename="favicons/favicon.ico"))


@app.route("/analyze", methods=["POST"])
def analyze() -> Response:
    mode = request.form.get("mode", "transfer")
    source = (
        request.form.get("wildcard_source", "manual")
        if mode == "wildcard"
        else request.form.get("source", "public")
    )
    team_id = request.form.get("team_id", "").strip()
    num_replacements = request.form.get("num_replacements", 4, type=int)
    team_cost = request.form.get("team_cost", 100.0, type=float)
    if (
        mode not in {"transfer", "wildcard"}
        or (mode == "transfer" and source not in {"public", "live"})
        or (mode == "transfer" and not 0 <= num_replacements <= 15)
        or (mode == "wildcard" and source not in {"manual", "live"})
        or (mode == "wildcard" and source == "manual" and not 0 <= team_cost <= 100)
    ):
        flash("Check the analysis options and try again.", "warning")
        return redirect(url_for("index"), code=303)

    try:
        filename = run_analysis(
            mode, team_id, num_replacements, team_cost, source=source
        )
    except (AccountError, live_wildcard.LiveWildcardUnavailable) as error:
        message = str(error)
        if mode == "wildcard":
            message = message.replace(" or use public picks.", ".").replace(
                " Use public picks.", ""
            )
        return _render_home(
            live_error=message,
            team_id=team_id if re.fullmatch(r"[0-9]{1,16}", team_id) else "",
            num_replacements=num_replacements,
            mode=mode,
        )
    except settings.PublicSquadError as error:
        flash(str(error), "warning")
    except Exception:
        flash("Could not run analysis. Try again.", "danger")
    else:
        session.pop("current_result", None)
        session["current_report"] = filename
        return redirect(url_for("view_report", filename=filename), code=303)
    return redirect(url_for("index"), code=303)


@app.route("/results")
def results() -> Response:
    legacy = session.pop("current_result", {})
    filename = session.get("current_report") or legacy.get("filename")
    if not filename:
        flash("No analysis results found. Please run an analysis first.", "warning")
        return redirect(url_for("index"))
    return redirect(url_for("view_report", filename=filename))


@app.route("/report/<filename>")
def view_report(filename: str) -> Response:
    folder = "reports"
    filepath = os.path.join(folder, filename)
    if not os.path.exists(filepath):
        flash("Report not found", "danger")
        return redirect(url_for("index"))

    with open(filepath, "r", encoding="utf-8") as f:
        content = f.read()

    details = []
    if content.startswith("Report details:\n"):
        header, _, content = content.partition("\n\n")
        details = header.splitlines()[1:]
    public_report = PUBLIC_REPORT_SOURCE in details
    if public_report:
        details = [
            line
            for line in details
            if line == PUBLIC_REPORT_SOURCE
            or line.startswith(("Target gameweek: ", "Snapshot retrieved: "))
        ]
    lineup_section, content = lineup_report.extract_lineup(content)
    free_section, content = free_transfer_report.extract_comparison(content)
    paid_section, content = free_transfer_report.extract_paid_comparison(content)
    chips_section, content = chip_report.extract_chips(content)
    live_sections, content = live_wildcard_report.extract_comparison(content)
    sections = live_sections + parse_report_content(content)
    if not public_report:
        sections = [
            section
            for section in (lineup_section, free_section, paid_section, chips_section)
            if section
        ] + sections
    display_name = format_report_name(filename)
    return private_account_response(
        app.make_response(
            render_template(
                "view_report.html",
                display_name=display_name,
                details=details,
                sections=sections,
            )
        )
    )


@app.route("/delete/<filename>")
def delete_report(filename):
    folder = "reports"
    filepath = os.path.join(folder, filename)
    if os.path.exists(filepath):
        os.remove(filepath)
        flash(f"Report {filename} deleted successfully", "success")
    else:
        flash("Report not found", "danger")
    return redirect(url_for("index"))


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "3006")),
        debug="fpl_account" not in app.extensions,
    )
