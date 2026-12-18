## Goal

Use the editable squad for weekly analysis while preserving public entry lookup and manual Wildcard planning. Depends on Phase 1. See `design/auth_plan.md`.

## Scope and acceptance

- Give the form explicit **Live account** and **Public Team ID** choices. Default to live when connected; opening or running public mode does not contact the private endpoints. Use the verified account ID for live mode; pass an explicit request-local ID to public lookup, falling back to configured `FPL_TEAM_ID`.
- At analysis time, fetch `/api/my-team/` for the verified ID. Normalize squad IDs, bank, purchase/sale prices, and any available selection, chip and transfer metadata. Record successful fetch time and source. Keep verified entry ID from connect; `/api/me/` need not run for every report.
- Use live bank and sale prices in the existing single-player affordability checks. In public mode label deadline picks and market-price estimates clearly. If live fetch fails, offer a public run explicitly and show **Reconnect** for account failures. Preserve successful **last synced** time when a fetch fails.
- Label source, snapshot time/gameweek where available, and target gameweek in new reports. Keep old reports readable. Make manual-budget Wildcard runnable without an account or Team ID; leave personalized Wildcard budgeting to the chip work.

## Verification

- Test two different public entry IDs, private/public snapshots with different squads and banks, sale-price versus market-price affordability, missing fields, failure messaging, and Wildcard without an entry. Use mocked upstream calls.
- Operator smoke test: after a normal saved squad change on FPL (or when live and deadline picks already differ), run both sources and compare picks and bank against FPL. Confirm the label distinguishes them. No transfer or hit is required to test the integration.
