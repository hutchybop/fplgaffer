# FPL 2026/27: `ep_next` backtest

- Forecast coverage: 15/15 finalized gameweeks.
- Finalized gameweeks missing a forecast: none.
- Scored appearances: 4,617 of 4,626 with minutes.
- Overall error: **74.80%**.
- Mean absolute error (points): **2.25**.
- Mean signed error: -0.46 (forecast minus actual).

## Baseline comparison

The baseline is the player's average points over the four most recent gameweeks already finalized in the saved snapshot.
- On 4,297 paired appearances, `ep_next` MAE was 2.26 vs 2.27 for the baseline.
- MAE improvement: 0.01 (positive favors `ep_next`).
- Gameweeks versus baseline: 5 wins, 0 ties, 9 losses.

## Availability check

This view includes players with minutes in at least one baseline gameweek, including their no-shows in the target week.
- 5,428 forecasts; 1,351 no-shows (0 blanks, 1,351 where the club played).
- No-shows with a positive forecast: 893.
- Overall error: 83.55%; MAE: 1.93.

Overall percentage error is total absolute error divided by total absolute actual points. It can exceed 100%. Zero-point appearances still contribute to the numerator.
See `breakdowns.csv` for gameweeks, forecast bands, positions, fixture counts, and snapshot lead times.
