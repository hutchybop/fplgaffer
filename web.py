"""Flask routes for analysis, account status, and saved reports."""

import logging
import os
import re
import secrets
import time
from typing import Optional
from zoneinfo import ZoneInfoNotFoundError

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

from analysis import weekly, wildcard
from config import constants, settings
from config.account_views import account_card, init_account, private_account_response
from config.forms import csrf_token, require_csrf
from config.fpl_account import AccountAccessError, AccountError
from models.live_wildcard import LiveWildcardUnavailable
from models.squad_snapshot import SquadSnapshot
from utils import format_date, report_store, report_view

logger = logging.getLogger(__name__)
app = Flask(__name__)
configured_secret = os.getenv("SECRET_KEY", "").strip()
app.secret_key = (
    configured_secret or os.getenv("FPLGAFFER_SESSION_KEY") or secrets.token_hex(32)
)
app.config.update(DEBUG=False, SESSION_COOKIE_SAMESITE="Lax")
init_account(app, configured_secret)

NAV_DEADLINE_CACHE_TTL = 300
_nav_deadline_cache = {
    "timestamp": 0,
    "data": {"nav_next_gw": None, "nav_deadline": None},
}


@app.get("/health")
def health():
    return {"status": "ok", "service": "fplgaffer"}, 200


@app.get("/deadline")
def next_deadline() -> dict:
    """Fetch the optional navigation deadline independently of page rendering."""
    now = time.time()
    if now - _nav_deadline_cache["timestamp"] < NAV_DEADLINE_CACHE_TTL:
        return _nav_deadline_cache["data"]

    try:
        bootstrap = settings.fetch_bootstrap_data(timeout=4)
        _, target = settings.gameweeks(bootstrap)
        data = {
            "nav_next_gw": target.get("id"),
            "nav_deadline": format_date.format_uk_deadline(target.get("deadline_time")),
        }
    except (settings.FPLDataError, ValueError, AttributeError, ZoneInfoNotFoundError):
        data = {"nav_next_gw": None, "nav_deadline": None}
    _nav_deadline_cache.update(timestamp=now, data=data)
    return data


def _load_snapshot(
    source: str, team_id: Optional[str], picks_weeks: tuple[int, ...] = ()
) -> SquadSnapshot:
    if source == "live":
        account = app.extensions.get("fpl_account")
        if account is None:
            raise AccountAccessError("Live account is unavailable. Use public picks.")
        return account.live_snapshot()

    entry_id = (team_id or constants.TEAM_ID or "").strip()
    if not re.fullmatch(r"[0-9]{1,16}", entry_id) or not 0 < int(entry_id) < 2**53:
        raise settings.PublicSquadError("Enter a valid Public Team ID.")
    if not picks_weeks:
        raise settings.PublicSquadError("No public deadline picks are available yet.")
    try:
        return settings.fetch_public_snapshot(int(entry_id), picks_weeks[0])
    except settings.PublicPicksNotFound:
        if len(picks_weeks) < 2:
            raise
        return settings.fetch_public_snapshot(int(entry_id), picks_weeks[1])


def run_analysis(
    mode: str,
    team_id: Optional[str] = None,
    num_replacements: int = 4,
    team_cost: float = 100,
    *,
    source: str = "public",
) -> str:
    """Resolve the request's inputs and publish the selected report."""
    bootstrap = settings.fetch_bootstrap_data()
    picks_weeks, target = settings.gameweeks(bootstrap)
    if mode == "transfer":
        if not target:
            raise settings.FPLDataError("No upcoming FPL deadline is available.")
        snapshot = _load_snapshot(source, team_id, picks_weeks)
        content = weekly.build_report(snapshot, bootstrap, target, num_replacements)
        base_name = f"GW_{target['id']}_report"
    elif source == "live":
        snapshot = _load_snapshot(source, None)
        content = wildcard.live_report(bootstrap, target, snapshot)
        base_name = f"Live_Wildcard_GW_{target['id']}_report"
    else:
        content = wildcard.manual_report(bootstrap, target, team_cost)
        base_name = "Wildcard_report"
    return report_store.save_report(base_name, content)


@app.get("/")
def index() -> Response:
    return _render_home()


def _render_home(
    *,
    live_error: Optional[str] = None,
    team_id: str = "",
    num_replacements: int = 4,
    mode: str = "transfer",
) -> Response:
    """Render the usual form or an explicit retry after a live failure."""
    account = account_card()
    try:
        reports = [
            {"filename": name, "name": report_view.report_name(name)}
            for name in report_store.list_reports()
        ]
    except OSError as error:
        logger.warning("Could not list report history (%s)", type(error).__name__)
        flash("Report history is unavailable.", "warning")
        reports = []
    response = app.make_response(
        render_template(
            "index.html",
            reports=reports,
            report_csrf=csrf_token() if reports else None,
            account=account,
            live_error=live_error,
            team_id=team_id,
            num_replacements=num_replacements,
            mode=mode,
        )
    )
    if account["enabled"] or reports:
        return private_account_response(response)
    return response


@app.get("/favicon.ico")
def favicon():
    return redirect(url_for("static", filename="favicons/favicon.ico"))


@app.post("/analyze")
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
    except (AccountError, LiveWildcardUnavailable) as error:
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
    except (settings.PublicSquadError, settings.FPLDataError) as error:
        flash(str(error), "warning")
    except Exception as error:
        logger.error("Analysis failed (%s)", type(error).__name__)
        flash("Could not run analysis. Try again.", "danger")
    else:
        session.pop("current_result", None)
        session["current_report"] = filename
        return redirect(url_for("view_report", filename=filename), code=303)
    return redirect(url_for("index"), code=303)


@app.get("/results")
def results() -> Response:
    legacy = session.pop("current_result", {})
    filename = session.get("current_report") or legacy.get("filename")
    if not filename:
        flash("No analysis results found. Please run an analysis first.", "warning")
        return redirect(url_for("index"))
    return redirect(url_for("view_report", filename=filename))


@app.get("/report/<filename>")
def view_report(filename: str) -> Response:
    try:
        content = report_store.read_report(filename)
    except FileNotFoundError:
        flash("Report not found", "danger")
        return redirect(url_for("index"))
    except (OSError, UnicodeError) as error:
        logger.warning("Could not read report (%s)", type(error).__name__)
        flash("Could not read the saved report.", "warning")
        return redirect(url_for("index"))
    details, sections = report_view.parse_report(content)
    return private_account_response(
        app.make_response(
            render_template(
                "view_report.html",
                display_name=report_view.report_name(filename),
                details=details,
                sections=sections,
            )
        )
    )


@app.post("/delete/<filename>")
def delete_report(filename: str) -> Response:
    require_csrf("report")
    try:
        report_store.delete_report(filename)
    except FileNotFoundError:
        flash("Report not found", "danger")
    except OSError as error:
        logger.warning("Could not delete report (%s)", type(error).__name__)
        flash("Could not delete the saved report.", "warning")
    else:
        flash(f"Report {filename} deleted successfully", "success")
    return redirect(url_for("index"), code=303)


if __name__ == "__main__":
    app.run(
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "3006")),
        debug=os.getenv("FLASK_DEBUG") == "1" and "fpl_account" not in app.extensions,
    )
