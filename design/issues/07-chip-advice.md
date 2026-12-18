## Goal

Score chip opportunities against holding, explain the scores with optional AI, and validate the connected workflow through the Flask UI. Depends on Phases 3–6. See `design/auth_plan.md`.

## Scope and acceptance

- Determine chip availability and timing from verified account fields and current season rules. Distinguish available, unavailable, active and unknown. Report recommendations only for eligible chips and respect chip interactions and expiry. In public mode do not claim account-specific chip availability from deadline picks.
- Define a documented score scale, visible inputs and a play/hold rationale. Use the baseline lineup for Bench Boost and Triple Captain; compare temporary Free Hit and persistent Wildcard scenarios against credible no-chip plans over appropriate horizons. Account for double/blank fixtures, availability uncertainty, selling prices and bank where relevant. Reuse the Wildcard optimizer when appropriate, preserving the manual-budget mode. Use only confirmed rules for retained-player versus new-player cost accounting. Suppress scores where evidence is insufficient.
- Keep Wildcard and Free Hit squad rebuilding separate from weekly transfer bundles. Use a dedicated chip prompt with computed scores, scenarios and availability; present the deterministic result on AI failure.
- Verify new and archived reports, public/live source labels, refresh and reconnect UX, Docker persistence, and operation without an AI key. Document how to use the completed UI and the constraints of the experimental FPL auth configuration.

## Verification

- Test availability and expiry, active-chip interactions, bench and captain calculations, temporary versus persistent horizons, missing projections and finances, and invalid AI output. Add a mocked full web flow from connected account through weekly results, fallback and reconnect.
- Operator smoke test: connect, run a live report, check lineup, transfer allowance and chips against FPL, confirm paid and free recommendations sell only baseline starters, then verify public fallback and archived report viewing. No lineup change, transfer or chip should be submitted by the app.
