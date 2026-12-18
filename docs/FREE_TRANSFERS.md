# Weekly transfer comparisons

The report compares holding the current squad with up to three bundles per
transfer count, from one to the confirmed remaining allowance. It scores
**the target gameweek only** using the [lineup projection policy](LINEUP.md).
`ep_next` is a next-gameweek input; form and points per game are fallbacks
for that same gameweek. There are no later-week projections, captaincy bonuses
or autosub points in the comparison. With no clear gain, holding preserves
flexibility for a later deadline.

## Live allowance and legality

The [FPL rules](https://fantasy.premierleague.com/en/help/rules) and
[2026/27 FAQs](https://fantasy.premierleague.com/en/help/faqs) specify the
five-free-transfer bank, the 20-transfer weekly cap, unlimited moves before
a manager's first deadline, and the special rules for Wildcard and Free Hit.
They also say that a squad over the club cap after a real-world player move
may be held but must return to the cap when making its next transfer.

The private endpoint has no official field contract. Public schema observations
of [`/my-team`](https://oas-official.whatthefpl.com/api/getmyteam) and
[consumer implementations](https://github.com/sertalpbilal/FPL-Optimization-Tools/blob/e0c7f416144609a80134e17b9d75b7f986284a76/src/multi_period_dev.py)
support `limit` as the allowance before `made`, not the balance after it.
For recognized bounded status (`cost` or `limited`) the planner uses
`max(0, limit - made)`, checking that `limit` is within 0–5 and `made` is
within 0–20. `cost` is not used to calculate the remaining count. The window
must match the upcoming deadline (including any reported snapshot event).
Unlimited status, active/pending Wildcard or Free Hit, and unknown or
incomplete state are reported separately without guessing a finite allowance.
Bench Boost and Triple Captain do not alter the ordinary transfer allowance.
Public deadline picks only support hypothetical individual replacements.

All sales use the live sale price and come from the baseline recommended XI.
All buys use current market prices and exclude the original 15. The search
keeps position counts unchanged and checks the final 15 against the three-player
club cap. It can use surplus from one swap to fund another; money is calculated
in integer tenths of £m. Missing prices exclude affected sales. A missing bank
prevents the search.

## Search and interfaces

The shortlist is the eight highest-projected and four cheapest eligible buys per
position. Each search depth keeps up to 32 high-scoring partial squads and 32
cash-rich partial squads. Partial candidates can be over budget or club limits
if another move can fix them. Only legal, affordable final squads are shown.
The search is approximate and can miss the best bundle or a feasible size.

`models.free_transfers.plan_free_transfers` returns the Hold score and scored
bundles with same-position `(out_id, in_id)` pairs and the resulting bank.
`FreeTransferPlan.gain()` is relative to Hold. Option IDs are local to the report;
they are not FPL IDs. The optional free-transfer AI receives
only report-local option IDs, public player names and projections. Account
identifiers, sale prices, bank balances, credentials and provider errors stay
out of the prompt. The application renders its own explanation for a validated
AI selection; the table is independent of AI availability.

## Paid transfers

`models.free_transfers.plan_weekly_transfers` returns the free plan and a paid
assessment (`None` for public snapshots). Both reuse the same baseline XI,
eligibility, budget checks and gameweek projection. The search extends the free
allowance by up to two moves, without exceeding 20 transfers including moves
already made. The best no-hit alternative is the top-scoring option among Hold
and free bundles, with Hold preferred on ties. Paid options are ranked by net
gain, preferring fewer moves on ties.

The [FPL rules](https://fantasy.premierleague.com/en/help/rules) specify a
four-point charge per additional move. In live `/my-team` data the planner
treats `cost` as a rate, not the total already incurred. Because the endpoint
is undocumented, paid advice requires a matched ordinary `cost` window and a
live rate matching the published rule. `limited` still supports a free
assessment, but is insufficient to confirm eligibility for paid moves.

The estimated points already incurred are `max(0, made - limit) × rate`.
They apply to every scenario and are shown separately. A paid option's gross
gain is its projected XI score minus the best no-hit XI score. Its net gain
deducts only `max(0, proposed moves - free moves remaining) × rate` from
that gross gain. A hit must project a positive net gain to beat the no-hit
plan; the margin is an estimate, and excludes future-week effects.

The paid prompt is separate and receives validated options with their
computed scores and comparisons. Remaining bank, account identifiers, and
already-incurred points are excluded. The comparison remains available with
AI disabled or on an invalid response.

## Deferred deployment verification

After all phases are complete, deploy using the private HTTPS and Atlas setup
in the [README](../readme.md), retaining the reports mount. Open `/health` on
the deployed app and expect HTTP 200. From the home page choose
**Connect FPL Account → Open PL sign-in in a new tab**. Sign in on the PL tab,
copy the resulting address into the FPLGaffer form, and submit
**Verify Connection** within 10 minutes. Expect **Connected** (or **Expiring
soon**) and a **Last synced** time. Restart the app and reload the page to
confirm the Atlas-backed connection persists.

On the official FPL Transfers page, note the free transfers shown for the next
deadline and privately check a starter's sale price and the current bank.
Select **Live account → Run Analysis** in FPLGaffer. In an ordinary transfer
window, expect the allowance to match FPL, the outgoing names to all be in the
displayed Starting XI, and each bank left to equal the starting bank plus
sale proceeds minus purchases. With zero free transfers, expect only Hold in
the free comparison.
With an already active/pending transfer chip or an unlimited window, expect an
explicit status and no ordinary transfer bundles. No FPL changes are needed.
In an ordinary window with paid options, compare the paid row's XI projection
against the stated best no-hit projection. Expect the difference to equal the
gross gain and subtract only four points per proposed move above the remaining
allowance. If FPL already shows a points hit this week, compare it with the
separate incurred figure. Where feasible, repeat against the same snapshot with
`ZEN_API_KEY` omitted; expect identical numbers and no AI hit assessment.
Then run **Public Team ID** and reopen an older report from history. Expect
hypothetical individual replacements only in public mode and the older report
to remain readable.
