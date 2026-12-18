## Goal

Show whether a legal paid transfer bundle beats the best no-hit alternative after deducting the points cost. Depends on Phase 5. See `design/auth_plan.md`.

## Scope and acceptance

- Extend bundle evaluation to bounded extra moves beyond the free allowance. Respect known transfer eligibility, season hit cost and transfer limits. Only allow outgoing players from the baseline recommended XI, use the same squad/budget checks as free bundles, and suppress definitive advice when the cost or allowance is unknown.
- Compare the best paid option against the best option among holding and free plans on the same horizon. Show projected gross gain versus that baseline, incremental points charged for proposed moves, net gain and bank remaining. Keep points costs already incurred separate so they are not counted twice. Tie or negative net gains should not be presented as worth paying for.
- Use a separate paid-hit prompt with validated scenarios and their computed comparisons. Display the numeric assessment even without AI. Explain uncertainty and avoid claiming that a projected gain is guaranteed.

## Verification

- Test a hit that pays off, a tie and a loss after cost, a case where “best free” differs from holding, an already-incurred hit, unknown cost, insufficient bank, and a bench player excluded from paid options.
- Browser smoke test: compare a paid and a free plan in one report and check the shown arithmetic; confirm the same net points are shown with AI disabled.
