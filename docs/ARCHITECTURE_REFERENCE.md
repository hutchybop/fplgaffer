# FPLGaffer architecture

## Request and report flow

`web.py` serves the Flask UI for weekly transfers and Wildcard analysis.
`POST /analyze` validates the form, fetches FPL bootstrap data, resolves the
deadline and squad source, and calls the chosen workflow in `analysis/`.
The workflow returns text; Flask publishes it under `reports/` and redirects
to `/report/<filename>`. `/results` redirects to the last report in the session.

`config/settings.py` reads and validates the public FPL feeds with timeouts.
It resolves the next eligible deadline separately from the last two closed
rounds. Public analysis tries the latest closed round first and checks the
previous one only if FPL returns 404 for the latest picks. Weekly analysis needs
an upcoming round; manual Wildcard can still produce a ratings-based squad
without one. The browser requests the navigation deadline separately through
`/deadline`; rendering a saved report does not wait on FPL.

| Workflow | Inputs | Recommendations |
|---|---|---|
| Weekly, public | Team ID and public deadline picks | Ratings and hypothetical swaps for projected starters. Sale proceeds are estimated from public market prices. |
| Weekly, live | Fresh editable squad, bank, and selling prices | Starting XI and bench, individual swaps, free and paid transfer comparisons, and chip advice where inputs support them. |
| Wildcard, manual | Public player data and manual budget | Ratings-based squad from eligible players, using market prices. |
| Wildcard, live | Fresh editable squad, bank, and selling prices | Hold, a ratings-based squad, and a rest-of-season comparison when the fixture feed supports it. |

`models/squad_snapshot.py` gives both squad sources a request-local representation
and uses integer tenths of £m for finances. Missing live values stay unknown.
If live analysis fails, the UI offers a separate public-snapshot or manual-budget
run. Reports label the source and, for public picks, the snapshot gameweek.

## Recommendations and AI

- `models/ratings.py` uses scikit-learn's `QuantileTransformer` and mode-specific
  weights in `config/constants.py`. `models/sort.py` groups and normalizes ratings
  by position.
- `analysis/weekly.py` uses the lineup, transfer, and chip planners in `models/`.
  The projected baseline XI defines the weekly sale pool. Known fixture counts
  can inform projections; an incomplete season feed cannot confirm a blank.
- `analysis/wildcard.py` uses the PuLP/CBC optimizer in
  `models/wildcard_optimizer.py`. The live comparison uses a fixed squad and a
  fresh legal XI each round. See [Live Wildcard](LIVE_WILDCARD.md) for assumptions.
- `ai/ai_advisor.py` calls OpenCode Zen's Responses interface for GPT models
  and Chat Completions for other models. AI is optional. Public transfer pairs
  and live commentary selections are checked against local options. Wildcard
  commentary explains a squad already selected by the optimizer. Private
  credentials and account finances stay local.

## Connected account and report storage

`config/account_views.py` keeps browser sign-in forms separate from
`config/fpl_account.py`, which handles the read-only FPL connection and persists
it in a single MongoDB Atlas document. The optional `python -m config.renew_fpl`
command uses the same renewal claim as web workers. Connected mode requires a
private single-user deployment; see the [README](../readme.md#optional-connect-a-premier-league-account)
for proxy access, session configuration, and smoke tests.

`utils/report_store.py` publishes complete text files atomically, using numbered
suffixes to keep concurrent runs from overwriting earlier ones. Report History
lists the newest files first. Deleting a report requires a POST with a
session-bound token from `config/forms.py`.
`utils/report_view.py` and the section readers interpret current and legacy
reports for `templates/view_report.html`. The Docker image runs Gunicorn as a
non-root user and expects the reports bind mount to be writable by that user.

## Feature references

- [Lineup policy](LINEUP.md)
- [Free and paid transfer comparisons](FREE_TRANSFERS.md)
- [Chip advice](CHIP_ADVICE.md)
- [Live Wildcard and replay](LIVE_WILDCARD.md)
- [Local validation commands](AGENTS.md#run-and-validate)

## Design and experiments

- [`design/plans/`](../design/plans/) stores planning notes.
- [`design/issues/`](../design/issues/) stores implementation issue write-ups.
- [`design/checks/`](../design/checks/) holds manual auth and AI checks. The
  automated suite lives in [`tests/`](../tests/).
- [`design/backtests/`](../design/backtests/) holds the replay scripts and
  published backtest results. Run the `ep_next` backtest from the repository
  root with `python -m design.backtests.ep_next_backtest --offline`; it
  regenerates the outputs from the bundled cache. To leave the bundled results
  untouched, copy the output directory and pass the copy with `--output-dir`.
