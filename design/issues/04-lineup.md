## Goal

Produce a deterministic next-gameweek starting XI, captain, vice-captain and ordered bench from the selected squad snapshot. Depends on Phase 2. See `design/auth_plan.md`.

## Scope and acceptance

- Use verified season formation rules: one starting goalkeeper, ten outfield players with legal positional counts, a reserve goalkeeper and three ordered outfield substitutes. Captain and vice are distinct starters. Do not suggest a roster change to solve the lineup.
- Use a documented projected-points policy based on available stats (start with `ep_next` if fit for the target gameweek), fallback inputs and expected availability. Account for legal autosub priority when ordering the bench. Specify tie-breaks and show how missing projections or uncertain availability affect advice.
- Return structured baseline XI, bench, captain/vice, gameweek and projection scores for later phases. Use the exact same baseline XI for report display and future outgoing weekly transfer eligibility. Public mode may recommend a lineup from the deadline snapshot with an explicit data-source label.
- Add a lineup section to weekly results that remains useful with AI disabled. An incomplete or invalid squad yields a clear unavailable state, not a partial XI presented as valid.

## Verification

- Test formation boundaries, goalkeeper separation, captain/vice, bench priority and legal autosubs, deterministic ties, unavailable players, and missing/incomplete squad data.
- Browser smoke test: run a weekly report with AI disabled, count 11 starters and four bench players, and verify that the gameweek and squad source are visible.
