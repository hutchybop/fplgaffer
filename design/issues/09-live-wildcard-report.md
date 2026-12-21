# Add a live-account Wildcard report with rest-of-season squad optimization

## Goal

Answer: **If I Wildcard at the next deadline and keep the resulting squad for
the rest of the season, which affordable rebuild does the model prefer?**
Show how it compares with holding the current squad and with the existing
ratings-based recommendation.

## Scope and acceptance criteria

- [ ] Wildcard Mode offers **Live account** and the existing **manual-budget**
  option. The latter is the current public-data workflow: it does not fetch a
  Public Team ID. Preserve its inputs, report output, optimizer, AI behavior
  and existing report history. Preserve weekly Transfer Mode and chip advice.
- [ ] Live analysis reads a fresh editable squad through the existing account
  connection, shows the target gameweek and UTC snapshot time, and requires no
  budget input. The rebuild budget is live bank plus the 15 players' verified
  selling prices. Use integer £0.1m amounts: outgoing players raise their
  selling price, new signings cost their current market price, and retained
  players stay in place without a sell-and-buy-back. Show the resulting bank.
  If live access fails or finances cannot be verified, explain the problem and
  offer an explicit manual run. Keep the report read-only.
- [ ] Show the four existing top-player tables. Build the live candidate pool
  from owned players, eligible top-rated candidates and a small set of
  inexpensive, regularly playing alternatives per position. Enforce 15
  distinct players (2 GKP, 5 DEF, 5 MID, 3 FWD), the applicable FPL club cap,
  buying eligibility and affordability. The live rest-of-season solve has no
  spending floor. A timeout or infeasible solve must not be presented as an
  optimal squad.
- [ ] Show the proposed squad, **Keep / Out / In**, estimated bank after the
  moves, the gameweek range and projected points versus Hold. If a legal,
  unchanged squad ties or beats the rebuild, prefer Hold. Report the scores
  with AI disabled or unavailable.
- [ ] Show the existing ratings-based approach as a separate live comparison.
  Apply the same live legality and affordability rules to its squad. Preserve
  the role of AI as optional commentary on that ratings-based pick, and show
  the model and notes when available. Send only public player data needed for
  the commentary; keep live account identifiers, credentials and finances
  local.

## Forecast and solver

- Optimize one fixed 15-player squad from the upcoming deadline through the
  final gameweek. Select a fresh legal XI each week. Score Hold, the
  ratings-based pick and the rest-of-season pick on identical fixtures and
  projections. Label the first version's metric as XI points before captaincy
  and autosubs, and make the fixed-squad assumption visible.
- Use the upcoming round's `ep_next` when available. For later weeks, use a
  documented estimate based on season performance, expected minutes and
  scheduled fixtures. Account for known blanks and doubles, distinguish a
  confirmed blank from missing fixture data, and avoid projecting next-round
  availability or recent form unchanged through the season. Disclose material
  gaps and withhold a full-season comparison when it cannot be supported.
- Reuse PuLP squad and XI constraints in `models/wildcard_optimizer.py` and
  the live budget precedent in `models/chip_advice.py`. Keep forecast and
  squad selection separate from Flask rendering and AI. Keep the full-horizon
  solve bounded and verify legality and affordability before rendering a result.
- Future transfers, price changes and advice on **when** to play the chip are
  outside this report's scope.

## Verification

- [ ] Test live selling prices that differ from market prices, budget exactly
  met, budget above the manual cap, retained players, club and squad limits,
  and Hold winning or tying. Test a short-term leader that loses over the
  longer horizon, blanks and doubles, missing inputs, season-end boundaries,
  solver timeout, and optional AI failing independently of the picks.
- [ ] Exercise the Flask run and report history with a mocked live account.
  Verify manual Wildcard and weekly transfer reports still behave as before.
  In a connected-account smoke test, reconcile the report's bank and selling
  prices against FPL without making a transfer or activating a chip.
- [ ] Replay multiple historical deadlines against Hold and the ratings-based
  pick under the same budgets. Use only inputs available before the relevant
  deadline and finalized FPL points for scoring. If full historical sequences
  or live snapshots are unavailable, label shorter windows or feasible sample
  squads as such and report the limits. Record sample size, comparable actual
  points and what the evidence supports. See the historical replay in
  `docs/FREE_TRANSFERS.md` for a precedent.
