## Goal

Compare holding the squad with feasible bundles of free transfers, then optionally have AI explain the strongest options. Depends on Phase 4. See `design/auth_plan.md`.

## Scope and acceptance

- Only players in the **baseline recommended XI** may be outgoing. Reject all owned players, including the bench, as incoming candidates. Apply the same rule to the existing weekly replacement display so the report never recommends selling a baseline bench player.
- Verify how this season's private transfer state maps to free transfers remaining and handle unlimited, chip-specific and unknown states explicitly. Public snapshots may show clearly labeled hypothetical individual replacements; they must not claim bundles are free without known allowance and account-specific sale proceeds.
- Generate options from one through the known remaining allowance, plus holding. Validate each whole bundle: shared bank and proceeds, distinct players, positional composition, club limits and season-specific conditions. Permit a downgrade to fund an upgrade where the bundle balances. Bound search runtime and describe limits if candidate pruning makes results approximate.
- Evaluate each hypothetical squad with the same projection policy, including recalculating the XI. Use a documented common horizon for comparison and distinguish next-GW inputs from estimates for later weeks. Compare with holding and show remaining bank and why holding may be better.
- Give a dedicated free-transfer prompt only scored, validated bundle IDs and supporting football data. Validate any selected IDs and render deterministic results if AI is disabled, unavailable or selects an unknown option.

## Verification

- Test zero/one/multiple free transfers, unknown allowance, a high-value bench sale being excluded, owned bench players being excluded as buys, combined budgets, funded upgrades, club caps, and invalid AI output.
- Browser smoke test: use a fixture with at least two free transfers and confirm that the report shows “hold” and legal bundles, and all outgoing names are listed in the displayed baseline XI.
