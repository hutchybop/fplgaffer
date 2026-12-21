# FPLGaffer development guide

## Run and validate

Use Python 3.11 from the repository root. The app runs with `python web.py`
locally and `web:app` under Gunicorn in Docker.

```bash
python -m pip install -r requirements-test.txt
python -m pytest tests/
python -m pytest tests/test_lineup.py
```

The test requirements include the application dependencies. Tests use synthetic
FPL responses, mocked AI, and an in-memory MongoDB mock. The tagged Docker
release runs the suite on Python 3.11 before publishing. There is no separate
Python package build.

With Black and Flake8 installed, check touched Python files with
`black --check <paths>` and `flake8 <paths>`. Follow the existing 88-column
formatting, absolute imports, and stdlib → third-party → project import order.
Type parameters and return values on new or changed module interfaces.

## Where to work

- **Routes and forms:** `web.py`, `templates/`, `config/forms.py`. Put analysis in
  `analysis/` and use POST with a session token for account actions and report
  deletion.
- **FPL data and accounts:** `config/settings.py`, `config/fpl_account.py`,
  `config/account_views.py`, and `models/squad_snapshot.py`. Keep requests
  bounded, preserve unknown finance and schedule fields, and distinguish public
  deadline picks from the live editable squad and the recommendation deadline.
- **Recommendations:** `models/` and `analysis/`. Preserve the baseline starting
  XI as the only weekly sale pool. Keep calculations independent of AI. Read
  the [architecture reference](ARCHITECTURE_REFERENCE.md) for mode-specific rules.
- **Report compatibility:** `utils/report_store.py`, `utils/report_view.py`, and
  the report section helpers. Preserve existing file names and test that archived
  reports still open when changing writers or parsers.
- **Deployment:** [README setup and connected-account checks](../readme.md#optional-connect-a-premier-league-account),
  `Dockerfile`, and `docker-compose-example.yml`. Keep account credentials,
  callback URLs, and private payloads out of logs, reports, AI inputs, and
  fixtures. `design/` holds standalone tools and replay inputs.
