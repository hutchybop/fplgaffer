# Live Wildcard

In Flask, choose **Wildcard Mode → Live account** to compare Hold with a
rest-of-season rebuild and the ratings-based pick. Each squad stays fixed through
GW38, with a legal XI selected each gameweek. The comparison scores XI points
before captaincy and autosubs. It assumes no later transfers or price changes.
The **Manual budget** option uses the existing public-data Wildcard report.

The report verifies the live bank and all 15 selling prices. It uses integer
tenths of £m: resulting bank = live bank + selling prices for departures −
current market prices for arrivals. Kept players do not move. Both rebuilds
require 15 distinct players, the FPL position counts and club cap, and eligible
buy-ins. The shortlist includes owned players, eligible top-rated players,
and up to four additional cheap regulars per position (at least 45 forecast
minutes per match). The ratings pick uses the existing composite ratings
objective on this live shortlist and budget. Neither live solve has a spending
floor. CBC has two seconds for the ratings solve and eight seconds for the
rest-of-season solve. Only proven optima within the shortlist are shown as
picks. The bottom **AI Recommendations** card uses the same squad summary,
diagnostics, and explanation prompt as manual-budget Wildcard. The AI receives
public player stats and market prices. The live budget, bank, and selling prices
stay local, and the AI never selects a squad.

FPL's `ep_next` is used as a round total for the next deadline, with a
confirmed blank scored zero. The fallback is a season estimate adjusted for
next-round availability. Later rounds multiply season points per minute by
expected minutes per match (season minutes divided by completed matches for
the current club, capped at 90) and the number of scheduled matches. The
estimate can be noisy with short samples or after club changes. Injuries,
suspensions, and recent form from the next-round inputs are not extrapolated
through the season. Players marked removed or unavailable and explicitly
unselectable project zero.

The fixture feed must cover every home-away pairing and assign each match to
a gameweek before the report treats any missing club in a round as a blank.
Unassigned matches, missing fixture records, or missing projections for a
comparison squad can withhold season scores. A ratings squad can still be
shown when season scoring is unavailable.

## Historical replay

Run `python -m design.backtests.replay_live_wildcard --offline` from the
repository root.
The replay uses the [pinned pre-deadline bootstrap captures and cached official
results](../design/backtests/ep_next_backtest_output/cache/) also used by the
[weekly-transfer replay](FREE_TRANSFERS.md#historical-replay). The capture
timestamps and target deadlines are checked against the official bootstrap;
scoring uses FPL `stats.total_points` for gameweeks marked finished and checked.

The replay covered **33 paired scenarios**, three ownership-weighted feasible
sample squads per deadline in **2026/27 GW2–12**. All three options in each
scenario use a £100.0m budget, market prices as proxy selling prices, and a
four-gameweek window. Historical editable squads, their actual selling prices,
and finalized full-season results were unavailable. Dated fixture-feed snapshots
were also unavailable: the replay assumes one match per club per round (as in
the included rounds), with neutral fixture difficulty for ratings. The squad
and each week's XI use projections from the starting deadline only.

| Option | Total actual XI points | Mean per scenario |
|---|---:|---:|
| Hold | 5,029 | 152.39 |
| Ratings-based pick | 5,694 | 172.55 |
| Four-week XI optimization | 5,505 | 166.82 |

XI optimization beat Hold in 21 cases and lost in 12 (+14.42 points per
scenario), and beat ratings in 18 cases and lost in 15 (−5.73 on average).
There were no ties or skipped scenarios. This sample supports an improvement
over these sampled Hold squads in these windows. The overlapping windows and
short horizon do not establish full-season performance or replay actual
manager finances or blank/double decisions.

## Connected-account smoke test

After deploying the new build to the existing private HTTPS app with its
reports mount, confirm `/health` returns HTTP 200. If needed, use **Connect
FPL Account** to sign in and verify the connection. In the official FPL
Transfers page, note the current bank and all 15 selling prices. Without making
any changes in FPL, run **Wildcard Mode → Live account**. Confirm the next
gameweek, UTC snapshot time, bank, and total selling prices. Check the Out prices
against FPL, then recalculate each resulting bank from the proposed Out/In
prices. Check that the live report reopens from history, then run **Manual
budget** to verify the separate workflow. No FPL transfer or chip activation is
needed.
