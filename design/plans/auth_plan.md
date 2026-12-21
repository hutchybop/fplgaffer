# FPLGaffer: connected account and recommendations plan

## Outcome

FPLGaffer should let a user connect their FPL account from the web UI, use their latest saved squad and transfer finances, then recommend a starting XI, bench order, transfers and chip usage. All recommendations are advisory. The app never submits FPL transfers, changes lineups or activates chips.

**Weekly analysis order:** Fetch the squad → recommend the starting XI and bench for the target gameweek → use that **baseline recommended XI** as the only pool of players to sell → compare free and paid transfer plans → assess chips separately. The bench is excluded from outgoing weekly suggestions, even if a bench upgrade would score well. Players already owned anywhere in the 15 cannot be bought as replacements. Recompute the lineup for hypothetical squads to measure the benefit, but never expand outgoing eligibility based on a hypothetical lineup. This restriction does not apply to the separate Wildcard or Free Hit squad builders.

## What is proven

- `design/auth_test.py` demonstrated browser sign-in, a manually pasted callback, PKCE code exchange, authenticated `/api/me/`, and a 15-player response from `/api/my-team/{entry_id}/`. Refresh and automatic redirect to FPLGaffer have not been proven.
- `FPL_OIDC_CLIENT_ID` is an explicit **deployment setting**, supplied by the operator. OIDC discovery gives endpoints and supported capabilities; it does not issue or discover the site's client ID. The ID used in the prototype identifies FPL's own web client, is public configuration, and comes with no third-party compatibility guarantee. Keep its known working callback in `FPL_OIDC_REDIRECT_URI` (`https://fantasy.premierleague.com/a/login` in the prototype). Document the tested pair in setup guidance instead of silently assuming it for every deployment. Users should never have to enter either value in the UI.
- The site may display `/en/a/login` after landing. Accept the tested localized form when parsing the pasted URL, but exchange the code with the **original configured redirect URI**. `https://fpl.longrunner.co.uk` can host the connection UI behind Nginx Proxy Manager without being registered with PL. Automatic callbacks there would require PL to allow that exact URI for a suitable client; the certificate and local DNS do not register it.
- The initial deployment is a **private, single-user** Flask/Docker app. Require operator-only access to the whole app before enabling connected mode, including reports. A LAN hostname alone is not user isolation. Shared hosting and support for multiple accounts are separate work.

## Current code and intended seams

| Area | Start with | Intended change |
| --- | --- | --- |
| Web flow | `web.py`, `templates/index.html`, `templates/view_report.html`, `docker-compose-example.yml` | Keep routes and templates focused on rendering and orchestration. Add account actions and keep report history readable. |
| Authentication | `design/auth_test.py` (reference) | Encapsulate connect, disconnect and token lifecycle behind a small account module. Keep OAuth protocol, persistence and upstream response handling out of the routes and recommendation code. |
| FPL data | `config/settings.py`, `config/constants.py` | Normalize public deadline picks and private editable picks to the same squad interface. Pass the entry ID explicitly; changing `os.environ` in `web.py` does not update the import-time `constants.TEAM_ID`. |
| Weekly analysis | `web.py`, `models/replacements.py`, `models/ratings.py` | Add pure modules for lineup selection and transfer bundle evaluation; reuse the ratings and candidate data where useful. Existing replacement filtering uses market price for outgoing players and does not model shared bundle budget. |
| Wildcard | `models/wildcard_optimizer.py`, `web.py` | Preserve manual-budget planning and remove its unnecessary public picks dependency. Keep the existing optimizer as the starting point for chip scenario reuse. |
| AI | `ai/ai_advisor.py`, `ai/ai_prompt.py` | Reuse the provider client. Keep separate prompt builders for free transfers, paid hits and chips. Models explain validated candidates; deterministic results remain available on provider failure or malformed output. |

### Shared data and behavior

- A squad snapshot carries its source (`live` or `public`), entry ID, retrieval time, source gameweek if known, player IDs, and available finances, selection and chip metadata. Keep the recommendation target gameweek distinct from the public snapshot gameweek. Missing private fields stay unknown; do not infer £0 in the bank or zero remaining free transfers from a missing field.
- Prefer integer tenths of £m for all affordability calculations. Use account-specific sale proceeds for outgoing players and current market price for incoming players. Track uncertainty explicitly in public mode. Verify the semantics of transfer/chip fields against sanitized observations and season rules, including special cases, before interpreting them.
- Public mode is always selectable. Live mode is preferred when connected. If live access fails, show why and offer **Run with public snapshot** for the selected entry; never silently label stale picks as live or present live-only conclusions from them. Show provenance in reports as well as in the form.
- Never put upstream tokens, callback URLs, PKCE verifiers or raw `/me/` payloads into Flask cookies, logs, reports, error flashes, test fixtures or AI requests. Flask's default session is client-side. Keep account data in a server-side store on a private Docker volume and keep it outside the report directory. Use a configured Flask secret instead of the current default for connected deployment. Commit only sanitized fixtures and intentionally selected files; the prototype may have generated sensitive files under `design/`.

## Phases — one clean agent context each

Run in order. Each issue is a standalone implementation brief sized for a **~150k-token context window**; that's a ceiling, not a reading target. Load this plan and one issue, inspect only the modules touched by that issue, and leave room for edits, verification and an end-of-phase summary. If a genuine dependency or provider behavior blocks acceptance, document exactly what remains unverified rather than starting the next phase.

| Phase | Issue brief | Depends on | Exit outcome |
| --- | --- | --- | --- |
| 1 | [Connect FPL from the web UI](issues/01-connect-account.md) | Prototype | Connect and disconnect without the console; validate the account and read its live squad. |
| 2 | [Use live squad data in analysis](issues/02-live-squad.md) | 1 | Live data drives reports, with a labeled public alternative; manual Wildcard still works. |
| 3 | [Renew tokens and handle reconnects](issues/03-token-renewal.md) | 1–2 | A connection survives access-token expiry; rotation is durable and failed renewals have clear recovery. |
| 4 | [Recommend the XI and bench](issues/04-lineup.md) | 2 | Deterministic next-gameweek lineup with the outgoing-player pool defined for later phases. |
| 5 | [Recommend free transfer bundles](issues/05-free-transfers.md) | 4 | Affordability and legality are calculated across bundles; AI discusses options from the baseline XI only. |
| 6 | [Evaluate paid transfer hits](issues/06-transfer-hits.md) | 5 | Paid options are judged against the best free option using net expected points. |
| 7 | [Score chip options and validate the full workflow](issues/07-chip-advice.md) | 3–6 | Chip scores and optional AI advice are shown; the complete connected and public workflows are regression-tested. |

### GitHub issue upload

Run from the repo root after `gh auth status` succeeds for an account that can create issues. These commands create new issues; run each once and record the URLs. Use the phase numbers as stable references if issue numbers are assigned out of order.

```bash
gh issue create --repo hutchybop/fplgaffer --title "Phase 1: Connect FPL from the web UI" --body-file design/issues/01-connect-account.md
gh issue create --repo hutchybop/fplgaffer --title "Phase 2: Use live squad data in analysis" --body-file design/issues/02-live-squad.md
gh issue create --repo hutchybop/fplgaffer --title "Phase 3: Renew FPL tokens and handle reconnects" --body-file design/issues/03-token-renewal.md
gh issue create --repo hutchybop/fplgaffer --title "Phase 4: Recommend the starting XI and bench" --body-file design/issues/04-lineup.md
gh issue create --repo hutchybop/fplgaffer --title "Phase 5: Recommend free transfer bundles from the starting XI" --body-file design/issues/05-free-transfers.md
gh issue create --repo hutchybop/fplgaffer --title "Phase 6: Evaluate paid transfer hits" --body-file design/issues/06-transfer-hits.md
gh issue create --repo hutchybop/fplgaffer --title "Phase 7: Score chip options and validate the full workflow" --body-file design/issues/07-chip-advice.md
```

### Prompt for a clean agent context

Replace `<phase issue>` with a GitHub issue number or the local issue path in the table above. Start with Phase 1, then reuse the prompt for each subsequent phase.

```text
Implement <phase issue> in FPLGaffer in this context window. Read docs/AGENTS.md,
design/auth_plan.md and the selected issue (use the corresponding design/issues/
file if GitHub is unavailable). Read git status and inspect the relevant entry points
and completed dependencies before editing. Treat the issue's acceptance criteria as
the scope; leave subsequent phases for their own windows.

FPLGaffer is a Flask app intended for a private Docker deployment. During
implementation, I run it locally with `python3 web.py`. Keep public mode and existing
report history usable. FPL connections are read-only. Keep logic outside Flask routes
where practical and keep all auth secrets and personal account data out of output,
AI requests, source control and fixtures. Do not read the prototype's auth cache files.
For weekly free and paid transfers, outgoing IDs must come only from the recommended
baseline XI for the target gameweek. Follow the selected issue's public-mode behavior.

Implement through the app's normal entry points and keep the result compatible with
the intended Docker deployment, but do not build or run Docker, use Docker Compose,
deploy to the server, or ask me to validate Docker during these phases. Those checks
will happen once all phases are implemented and tested locally. Treat any issue's
deployment smoke test, live Atlas connection, and real PL sign-in as deferred final
deployment checks, not blockers for phase completion. Do not require Atlas or real
PL credentials for local tests.

Add focused tests in tests/ with sanitized FPL fixtures; mock upstream FPL and AI
calls. Run those tests, the full available test suite (`python -m pytest tests/`
using the repo environment), and the repo lint/format checks on touched Python files
without reformatting unrelated code. Perform the issue's browser checks locally with
mocked data where possible; keep the app runnable via `python3 web.py`. If a check
cannot be performed locally because it requires deployment, Atlas, or my PL sign-in,
record it as deferred and give exact steps and expected results for the eventual
deployment, without asking me to paste secrets or private responses into chat.

Finish with what changed, local verification results, deployment checks deferred
until all phases are complete, and any interface decisions or unresolved assumptions
the next phase needs.
Do not implement the next issue or publish changes unless asked.
```
