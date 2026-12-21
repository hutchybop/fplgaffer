# Backtest FPL's `ep_next`

Measure how close FPL's published next-gameweek forecasts are to actual points
for players who took the pitch, and whether `ep_next` beats a simple forecast
available at the same time. Keep the experiment in `design/`.

**Feasibility:** As of 20 December 2026, 2026/27 **GW1–15** have both official
final results and verified pre-deadline forecast snapshots. GW16 is still open.

## 1. Establish forecast coverage

The app's [`fetch_bootstrap_data()`](../config/settings.py#L65) reads the public
[`bootstrap-static`](https://fantasy.premierleague.com/api/bootstrap-static/)
endpoint without signing in. Use the same raw `elements[].ep_next` field.
Following the [app's lineup policy](../docs/LINEUP.md#projections), assign it to
the event marked `is_next` **in the saved response**. Test the raw value before
applying any app-specific availability adjustments or fallbacks.

The live bootstrap is a current snapshot. Today's `ep_next` cannot backfill
earlier weeks. The public player history
([example](https://fantasy.premierleague.com/api/element-summary/1/)) supplies
historical results, but its match records do not include `ep_next`.

Use [Randdalf/fplcache](https://github.com/Randdalf/fplcache) for historical
forecasts. Its [capture script](https://github.com/Randdalf/fplcache/blob/333253c6fee1506d32ebccf7160cffd2b6dc4271/cache.py)
saves the official bootstrap response as XZ-compressed JSON with a UTC capture
timestamp. The following captures were checked for a matching official
deadline, the correct `is_next` event, and numeric player forecasts. Paths
are relative to the [pinned `cache/2026` archive](https://github.com/Randdalf/fplcache/tree/333253c6fee1506d32ebccf7160cffd2b6dc4271/cache/2026).

| GW | Capture path | Before deadline |
|---:|---|---:|
| 1 | `8/21/1300.json.xz` | 4h 30m |
| 2 | `8/28/1103.json.xz` | 6h 27m |
| 3 | `9/4/1610.json.xz` | 1h 20m |
| 4 | `9/12/1031.json.xz` | 1h 59m |
| 5 | `9/18/1614.json.xz` | 1h 16m |
| 6 | `10/10/0529.json.xz` | 4h 31m |
| 7 | `10/17/0400.json.xz` | 6h |
| 8 | `10/23/1652.json.xz` | 38m |
| 9 | `10/31/0509.json.xz` | 5h 51m |
| 10 | `11/6/0608.json.xz` | 12h 22m |
| 11 | `11/21/0646.json.xz` | 4h 14m |
| 12 | `11/27/0755.json.xz` | 10h 35m |
| 13 | `12/1/0140.json.xz` | 16h 50m |
| 14 | `12/5/0714.json.xz` | 3h 46m |
| 15 | `12/12/0540.json.xz` | 7h 50m |

Use the latest verified capture strictly before each deadline. Record source
revision, capture time, deadline, and lead time; the forecasts run from 38
minutes to nearly 17 hours before deadline, so check whether older captures
change the conclusions. For future weeks, report any gaps and save official
bootstrap responses at a consistent lead time, for example one hour before
deadline. Never substitute `ep_this` or a later forecast for a missing
`ep_next`.

## 2. Join forecasts to final scores

1. Select bootstrap `events` where `finished` and `data_checked` are both true.
   As of 20 December 2026, the latest such event on the live API is GW15.
2. Fetch `/api/event/{gw}/live/` once per finalized gameweek
   ([GW1 example](https://fantasy.premierleague.com/api/event/1/live/)).
   Use `elements[].id`, `stats.minutes`, and `stats.total_points`. The points
   are the player's gameweek total, so a double gameweek is one forecast and
   one result; do not multiply `ep_next` by fixture count.
3. Join on season, gameweek, and FPL player ID. Keep the historical player name,
   club, and position from the forecast snapshot for reporting. Count missing
   or invalid forecasts and unmatched IDs separately. Preserve numeric zero
   and negative forecasts and never treat missing points as zero.
4. For the headline, include every matched player-gameweek with **minutes > 0**.
   A one-minute cameo counts; so do zero and negative points when the player
   played. This removes season-long non-players and individual no-shows. Across
   GW1–15 the results API returned 9,950 player-gameweek rows, of which 4,626
   had minutes (including 229 with zero points and 52 with negative points).
   These are results counts before matching any forecasts.
5. Also show a separate availability check for players who had played in at
    least one of the four most recent gameweeks finalized by the snapshot time.
    Include their no-shows using the recorded points, and break out blank
    gameweeks separately from missed appearances when their club played. Report
    the error metrics for this group, its no-show count, and how many no-shows
    had a positive forecast. The headline measures accuracy given an appearance;
    this second view shows how missed appearances affect decisions.

## 3. Score each forecast and pool the results

Let `forecast` be raw `ep_next` and `actual` the final player points.

| Metric | Calculation | Meaning |
|---|---|---|
| Signed error | `forecast - actual` | Positive means overprediction |
| Absolute error | `abs(forecast - actual)` | Miss in FPL points |
| Row percentage error | `100 × absolute error / abs(actual)` | Blank when actual is zero; the row still counts in the pooled metrics |
| Overall percentage error | `100 × sum(absolute errors) / sum(abs(actual))` | Headline percentage, pooled over all included player-gameweeks |
| Mean absolute error (MAE) | `sum(absolute errors) / row count` | Typical miss in points per player-gameweek |
| Mean signed error | `sum(signed errors) / row count` | Overall tendency to over- or underpredict |

For example, forecasts of 4 and 2 against actual scores of 6 and 0 give
absolute errors of 2 and 2. The overall error is `4 / 6 = 66.7%` and the
MAE is `2.0` points, even though the second row has no individual percentage.
The pooled percentage can exceed 100%; it is an error measure, so lower is
better. If the pooled denominator is zero, report the percentage as unavailable.
Pool across rows rather than averaging the individual percentages or letting
a player with one appearance count as much as a player with fifteen.

## 4. Decide whether it is useful

- Compare against a simple baseline: each player's average total points over
  their recorded results in the four most recent gameweeks finalized in the
  saved forecast snapshot. Use explicit zeroes for no-shows and skip missing
  results. This baseline does not need a historical fixture schedule. Use only
  rows with both forecasts for the head-to-head comparison: GW1 and players
  without prior results still count toward raw `ep_next` error.
- Show the change in MAE versus the baseline, the number of gameweeks it
  beats the baseline, and average forecast versus average actual by forecast
  band. Also break out position and single versus double gameweeks with
  sample sizes. The band averages show whether a 5-point forecast generally
  returns around 5 points even when individual results vary.
- Treat `ep_next` as useful if it consistently beats the baseline by a
  meaningful amount in points, including on the latest covered gameweeks, and
  higher forecasts translate to higher actual scores. Judge weekly expected
  points and player ordering separately: a stat can rank players usefully
  while still overpredicting their points.

## 5. Deliverables for the experiment

Implement a standalone runner under `design/` that caches public API responses
locally and can rerun against the same snapshot inputs. Produce a coverage table,
a player-gameweek CSV (ID, name, GW, snapshot timestamp/source, minutes,
forecast, actual, errors, inclusion status), a per-player summary with gameweeks
played and scored, forecast and actual totals, and that player's pooled
percentage error and MAE. Produce a season summary with the pooled error and
baseline comparison. Before scoring the full set, verify one gameweek by hand
and check the join and metrics on a double, a no-show, and an appearance worth
zero or negative points.
