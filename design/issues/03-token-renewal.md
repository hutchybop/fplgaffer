## Goal

Keep the account usable across access-token expiry with automatic renewal and a clear reconnect path when the provider session ends. Depends on Phases 1–2. See `design/auth_plan.md`.

## Scope and acceptance

- Verify whether the configured first-party flow actually issues refresh tokens and renews them. Record only sanitized results. Implement pre-expiry refresh on demand, plus one refresh-and-retry for an upstream response that genuinely indicates expired auth. Avoid retry loops; distinguish transient upstream failure from loss of the session.
- Serialize renewal across web workers and atomically persist rotated credentials before subsequent requests use them. If a valid response omits a new refresh token, preserve the current one. Ensure disconnect or replacement cannot be undone by an in-flight renewal. Explain recovery if the provider rotates a token but persistence fails.
- Show **Connected**, **Expiring soon**, **Reconnect needed**, or **Disconnected** as appropriate and show the last successful live squad sync. Public mode remains usable. If provider refresh is unsupported or revoked, guide the user back through the same connect flow.
- Add an opt-in scheduled renewal entry point using the same locking and storage path as on-demand renewal. Run it from a single scheduler outside the web workers; keep on-demand refresh as the default. Do not assume perpetual authentication or claim a guaranteed refresh window.

## Verification

- Test fresh and expired tokens, rotation and restart, omitted refresh token, concurrent refresh attempts, revoked session, transient failures, and disconnect during renewal. Exercise the scheduled entry point without requiring a live scheduler in tests.
- Operator smoke test: after initial connect, exercise the refresh path with the private deployment and verify a subsequent live analysis succeeds without pasting a new callback. If PL does not issue or renew a refresh token, record that limitation and verify **Reconnect needed** instead.
