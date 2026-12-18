# Weekly chip advice

Run **Transfer Mode (Weekly)** with **Live account** selected. The report shows
the target gameweek, recommended XI and bench, free and paid transfer
comparisons, then **Chip advice**. Chip squads are separate scenarios. The app
never submits lineups, transfers or chips to FPL. **Public Team ID** still
works for deadline picks; its chip statuses are **Unknown** and it shows no
account-specific chip scores. **Wildcard Mode (Long Term)** still builds a
standalone squad from a manual budget without an account or Team ID.

## Status and timing

The [2026/27 rules](https://fantasy.premierleague.com/en/help/rules),
[FAQs](https://fantasy.premierleague.com/en/help/faqs), and
[season chip announcement](https://www.premierleague.com/en/news/4679879/whats-happening-with-fpl-chips-in-202627)
specify four chips per half: the first expire at the GW19 deadline, the second
at the GW38 deadline. Unused chips don't roll into the next half. A Free Hit
can't be used in consecutive gameweeks, and transfer chips aren't available
before the first deadline for a manager.

FPL's private response isn't a supported third-party contract. The
[observed `/my-team` schema](https://oas-official.whatthefpl.com/api/getmyteam)
provides `name`, `status_for_entry`, `start_event`, `stop_event` and
`played_by_entry`. FPLGaffer requires a matching live upcoming window and an
explicit available status with an empty played list to score a chip. It uses
the window, rather than `number`, to distinguish the two copies. Active or
pending counts as **Active** and blocks all other chips. An already used or
explicitly unavailable chip is **Unavailable**. An expired first-half row
cannot establish second-half availability. Missing, ambiguous or stale
evidence stays **Unknown**. A chip can be **Available** even when its score is
withheld for lack of projection or budget evidence.

## Scoring and inputs

Scores are **projected incremental FPL points** over the indicated horizon.
Zero is no change; negative favors holding. Each comparison shows its point
inputs. These are estimates, not predictions of the optimal week to use a chip.

| Chip | Compared with keeping the chip | Play margin |
| --- | --- | ---: |
| Bench Boost | Same baseline XI. The four projected bench scores, less a conservative estimate of the points the bench could already contribute via autosubs. | 8 |
| Triple Captain | Same baseline captain and vice. Adds one extra copy of the expected captain bonus, including vice points weighted by the chance the captain doesn't play. | 6 |
| Free Hit | Best displayed Hold/free/paid plan for this gameweek. The temporary squad scores only in the target gameweek; the original squad and bank return for the following gameweek. | 10 |
| Wildcard | Best displayed Hold/free/paid plan over four gameweeks (or through GW38 if sooner). Each plan keeps its resulting squad and selects a fresh XI each week. | 12 |

At the last eligible deadline a positive score qualifies. If several chips
qualify, only the one with the highest score relative to its usual margin gets
**Play**; others get **Hold**. A GW19 Free Hit also blocks the newly issued
Free Hit in GW20. FPLGaffer flags that trade-off without forecasting the value
of GW20's chip.

The chip model uses the [lineup projection policy](LINEUP.md): `ep_next` when
available for the target week (already a gameweek total), otherwise per-fixture
form or points per game. Blank teams get zero and multiple fixtures scale the
per-fixture fallback. Projections are discounted for appearance uncertainty.
Later weeks reuse current availability status and per-fixture form or points
per game; future recovery dates, price changes, fixture difficulty and future
transfers are not modeled. Bench Boost's estimated normal cover uses the
chance of a keeper absence for the reserve keeper and of any outfield absence
for the outfield bench, assuming independent appearances. It deliberately
allows more cover than the autosub formation rules might permit.

Rebuilds optimize projected XI points under FPL's squad and club limits. The
no-chip comparison re-scores the displayed weekly options over the same
horizon, subtracting new paid charges; the Wildcard also gets credit for any
verified existing charges it removes. Rebuilds don't count captain bonuses,
autosubs or a future free-transfer balance. The weekly planner is bounded,
so the comparator is the best of the displayed plans, and the longer
Wildcard comparison does not account for improving the ordinary squad with
additional moves in later weeks.

Affordability uses `bank + sale proceeds for departures ≥ market prices of new
signings`, all in £0.1m. An unchanged player is neither sold nor repurchased:
the optimizer's equivalent total-squad constraint charges only the sale
proceeds forgone by keeping that player. See the [official transfer and price
guide](https://www.premierleague.com/en/news/2174907/fpl-basics-explained-how-to-make-transfers).
Funds and prices from an earlier squad aren't reconstructed. After any live
moves this gameweek, a Free Hit score is withheld because the pre-transfer
squad and bank cannot be verified from the live snapshot. Missing fixtures,
live finances or meaningful projections can also withhold a score, as can an
unavailable solver or failure to find an optimal squad within its time limit.

The optional chip prompt receives derived availability and comparison totals,
without account identifiers, player lists, raw finances or auth data. AI can
choose a validated explanation for a scored decision; deterministic results and
rationale are always shown, including when there is no `ZEN_API_KEY`. Reports
capture the conditions at generation time. Reopening one in **Report History**
doesn't refresh it or require FPL access.

## Deferred deployment checks

1. Follow the [private HTTPS, Atlas and persistence setup](../readme.md#optional-connect-a-premier-league-account).
   Start with no `ZEN_API_KEY`. Verify **Connect FPL Account** using the
   operator's browser and PL callback. Expect **Connected** or **Expiring soon**
   with **Last synced**. A real sign-in, live Atlas and Docker are needed here.
2. Select **Live account** and run a weekly report. Expect the live source,
   upcoming gameweek, 11 starters and 4 bench players, ordinary transfer
   allowance when confirmed, and live chip status/expiry. Compare the squad,
   transfer allowance and chip state with FPL, and check that all sales in both
   weekly transfer tables belong to the baseline XI. Scores should still appear
   wherever inputs are sufficient with no AI key. Reload FPL and confirm no
   lineup, transfer or chip changed.
3. Restart the app container with the same Atlas configuration, `SECRET_KEY`
   and reports mount. Expect the connection and sync time to survive. Open both
   the new chip report and an older report from history. Both should retain
   their original content.
4. Follow the [deferred renewal smoke test](../readme.md#deferred-deployment-renewal-smoke-test).
   Successful renewal should produce another live report and update the sync
   time. If renewal is unavailable or rejected, expect **Reconnect needed**
   and **Run with public snapshot** after a failed live run. Select the public
   option and expect the public source, unknown chips, and no chip scores.
   Verify archived reports still open and that reconnecting restores live
   analysis. No callback, token, Atlas credential or private response needs to
   be copied outside its normal UI or configuration.
