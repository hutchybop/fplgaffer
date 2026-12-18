## Goal

Connect a single FPL account through the Flask UI using the browser sign-in and manual callback flow proven in `design/auth_test.py`. Read `design/auth_plan.md` for deployment and data handling constraints.

## Scope and acceptance

- Add an account card to the home page: **Connect FPL Account**, instructions to open PL sign-in in a new tab and paste the resulting address, and **Connected**, **Reconnect**, and **Disconnect** actions as appropriate. Display only the verified entry ID and useful status. Missing OAuth configuration leaves public usage available.
- Get client ID and redirect URI from operator config. Keep a short-lived, one-time PKCE transaction server-side, tied to the initiating browser; require matching state before exchange. Validate the callback's expected origin and known path variants, reject malformed or duplicate parameters, and never fetch the pasted URL. Use the original redirect URI for exchange. Make cancellation and expired/used callbacks recoverable with a new connection attempt.
- Submit the callback and disconnect via CSRF-protected POSTs. Validate `/api/me/` and a successful `/api/my-team/` read for that entry before marking connected. Persist only necessary account and token metadata in a private server-side store with restricted access, usable across Docker restarts; remove local tokens on disconnect. Keep any existing connection intact on failed replacement.
- Document single-user/private deployment, required Flask secret and operator-only access (including reports and direct container access). Add ignores for prototype secret caches and relevant local store files. Do not copy prototype caches or its console output. Leave analysis routing and token renewal to later phases.

## Verification

- Test happy path, localized callback, wrong origin/state, missing or expired transaction, replay, account without a team, failed team validation, disconnect and disabled configuration. Mock the identity and FPL endpoints; assert failures and logs omit secrets and raw profile data.
- Operator smoke test: on the private deployment, connect with the tested client configuration using only the web UI, see **Connected** after a successful squad read, restart the container and see the connection remain, then disconnect and confirm public analysis is still available.
