# Compare free and paid transfers over four gameweeks

## Goal

Show whether a legal transfer bundle is a one-week punt or a lasting upgrade,
and whether paying for extra moves is worth it. Keep the existing next-gameweek
view while adding a common horizon of the upcoming gameweek plus the next three,
ending at GW38 if sooner.

The GW1–15 backtest found that raw `ep_next` missed by about 2.25 FPL points per
appearance and barely beat a recent-scoring baseline. The overall player rating
was similarly competitive as a ranking, but it does not estimate FPL points.
Use projected points for squad comparisons and leave the rating unchanged.

## Free transfers

- Show **Hold** and legal bundles with their projected gain versus Hold for the
  next gameweek and across the full horizon. Show the gameweek range and bank
  remaining.
- Pick a fresh legal XI each week for both Hold and the resulting squad. Assume
  both squads are unchanged after the proposed moves, and label that assumption
  in the report. Compare XI points before captaincy and autosubs, as today.
- Rank bundles by their gain over the full horizon. Retain a strong one-week
  option when it differs from the longer-horizon options, and distinguish a
  **one-week punt** whose initial gain does not carry through the horizon.
  Prefer Hold on ties. Show Hold as a reasonable option when the preferred
  forecast and the alternative disagree about whether a move improves on it.
- Include both next-week and horizon-long prospects in the bounded search so a
  good longer-term buy isn't discarded by a next-week-only shortlist. Preserve
  the cash-raising candidates needed to find funded upgrades.

## Paid transfers

- Compare paid bundles against the best option among Hold and the free bundles
  **over the same horizon**. The best free option may differ from the
  next-gameweek leader. Preserve the existing limit on extra paid moves.
- Show gross gain, incremental points charged, net gain and bank remaining.
  Deduct four points per proposed move above the verified remaining allowance,
  once. Keep already-incurred charges separate.
- Re-score the same paid bundles and the available no-hit alternatives under
  a second points forecast. Mark a paid option **Borderline** when it beats the
  best no-hit alternative after charges under one forecast but not the other.
  Only present a hit as worthwhile if it has positive net gain under both.
  Use the best no-hit alternative for each forecast; it may differ between them.
- If the full horizon or second comparison is unavailable, explain why. Keep
  the existing one-week figures available where they can be calculated, but
  don't recommend a hit based on incomplete evidence.

## Projection and integration

- Keep the app's availability-adjusted `ep_next` with its existing fallbacks
  as the primary upcoming-week estimate. For later weeks, start with a
  per-fixture estimate using form and points per game, and account for blanks
  and doubles using the schedule. Don't carry `ep_next` or its next-round
  appearance percentage forward as if it applied to those weeks.
- Use a simple recent-scoring forecast as the alternative. Use only inputs
  available at the deadline, document the formula and availability treatment,
  and distinguish a confirmed blank from missing schedule data. Reuse the
  same projections for Hold, free bundles and paid bundles within each
  comparison. Reuse the existing legal-XI selection.
- Extend the shared planner in `models/free_transfers.py`. Keep verified
  allowance, live sale prices, outgoing players from the baseline XI, budget,
  squad composition and club limits intact. Keep the existing public-snapshot
  behavior.
- Keep the existing one-week options and scores available to chip advice so
  Free Hit and Wildcard comparisons don't change as a side effect. Keep lineup
  recommendations and overall player ratings on their existing logic.
- Show all figures without AI. Any AI explanation should use only validated
  options and the planner's computed figures.

## Verification and rollout

1. Implement free comparisons first, then paid comparisons using the same
   horizon scoring.
2. Verify a one-week winner that loses over four weeks, a blank and double,
   an incomplete or season-shortened horizon, a best no-hit plan that differs
   from Hold, and a hit that only pays off under one forecast. Check that the
   charge is deducted once, the existing restrictions still apply, and the
   numeric report works with AI disabled.
3. Before making the new ordering and recommendations the default, replay the
   old and proposed comparisons on identical squads, budgets and allowances
   using pre-deadline snapshots and fully finalized four-week windows. Use
   feasible sample squads if historical account data is unavailable and label
   that limitation. Select each week's XI using information available before
   its deadline, then score it with official results. Compare actual net
   points gained and the share of recommended hits that paid off. Report
   sample sizes and explain whether the evidence supports switching.
