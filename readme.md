# 🧠 FPLGaffer

**FPLGaffer** is a Python-based Fantasy Premier League (FPL) web assistant for weekly transfers and Wildcard selections. It rates all FPL players, reviews your current team, and suggests transfer or Wildcard options with optional AI-powered recommendations via **OpenCode Zen**.

---

## ⚽ Analysis and report history

- **Transfer Mode:** Review player ratings and hypothetical replacements for up
  to 11 projected starters. Public Team ID uses deadline picks. A connected
  account adds a recommended starting XI and bench, free and paid transfer
  comparisons, and chip advice.
- **Wildcard Mode:** Choose a manual budget or compare the current live squad
  with a ratings-based pick and a rest-of-season rebuild. The optimizer selects
  the squad; optional AI explains the locally computed options.

Ratings use scikit-learn's `QuantileTransformer`. Reports are saved as text
under `reports/`. Use **Report History** to reopen or delete them. The history
shows the newest reports first, and repeat runs create separate files. See the
archived [transfer](Example_GW_report.txt) and [Wildcard](Example_Wildcard_report.txt)
examples for the original report format.

---

## ⚙️ Setup

### 1. Clone the Repository
```bash
git clone https://github.com/hutchybop/FPLGaffer.git
cd FPLGaffer
```

### 2. Create a Virtual Environment
Use Python 3.11, the same version as the Docker image.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
```

### 3. Install Dependencies
```bash
python -m pip install -r requirements.txt
```

For tests, install `requirements-test.txt` and run `python -m pytest tests/`.
The tests use an in-memory MongoDB mock and do not need an Atlas connection.
The tagged Docker release runs this suite before publishing.

### 4. Create a `.env` File

Copy `.env_example` to `.env` and set any optional values you want to use:

```bash
cp .env_example .env
```

```bash
FPL_TEAM_ID=
ZEN_API_KEY=
AI_MODEL=gpt-5.4
```

`FPL_TEAM_ID` is only a fallback when a public Team ID isn't entered in the
form. Leave `ZEN_API_KEY` blank to disable AI; core analysis and Wildcard
optimization still run.

---

#### 🔍 How to find your `FPL_TEAM_ID`
1. Log in to your FPL account.  
2. Go to **"Points"** or your team page.  
3. Look at the URL — your ID is the number shown here:  
   ```
   https://fantasy.premierleague.com/entry/<team_id>/event/7
   ```

---

#### 🧠 Get your OpenCode Zen API key
Sign in and create an API key at:  
👉 [https://opencode.ai/auth](https://opencode.ai/auth)

Use your key as `ZEN_API_KEY` in `.env`.

---

## 🚀 Run the Web App
Once your `.env` is configured:
```bash
python3 web.py
```

Then open `http://localhost:3006` and choose Transfer or Wildcard mode in the UI.
The local server binds to loopback by default. `HOST` and `PORT` can override
its address. Debug mode is off by default; `FLASK_DEBUG=1` opts in for local
development when the connected-account feature is disabled.

For Docker, see [`docker-compose-example.yml`](docker-compose-example.yml).
The image serves the app on port 3006 with Gunicorn and exposes `/health` for
container checks. Keep the `./reports:/app/reports` mount writable by the
non-root app user. The filesystem backing the mount must support hard links for
atomic report publication. A stable `SECRET_KEY` keeps sessions valid across
restarts; without one, public-only sessions use a key generated at startup.

### Optional: connect a Premier League account

Connected mode is for a **private, single-user deployment**. Before enabling it,
require operator-only access to the entire app, including report history and
direct access to the container. For Docker behind Nginx Proxy Manager, use HTTPS
and an operator-only access policy for every route, publish no app port, and
restrict who can reach the app on its Docker network. A LAN hostname alone
doesn't restrict access. Keep Flask debug mode off and disable request-body
logging for the app at the proxy and in any monitoring tools.

Set these in the operator's `.env`, then recreate the container to load them:

```dotenv
FPL_OIDC_CLIENT_ID=bfcbaf69-aade-4c1b-8f00-c1cb8a193030
FPL_OIDC_REDIRECT_URI=https://fantasy.premierleague.com/a/login
MONGODB_URI="mongodb+srv://USER_NAME:PASSWORD@CLUSTER.mongodb.net/fplgaffer?retryWrites=true&w=majority&appName=DB_NAME"
```

Set `SECRET_KEY` to a stable, private random value of at least 32 characters
(generate one locally with `python -c 'import secrets; print(secrets.token_hex(32))'`).
The client ID above is public configuration for FPL's web client; `/a/login`
is the redirect used in this repo's prototype. PL can change what its client
permits. The app also accepts the `/en/a/login` landing address and exchanges the
code using the original configured URI. Your own app hostname is not a PL callback.

Use your Atlas cluster with a **dedicated database and database user** for
FPLGaffer. Give the user `readWrite` on `fplgaffer` only, and allow the Docker
host's outbound IP (or private network path) in Atlas Network Access. Copy the
Atlas Drivers URI, include the app database name before `?`, and keep the Atlas
connection options. URL-encode special characters in the database password.
Keep `MONGODB_URI` private in `.env`; the app requires TLS with certificate
and hostname validation. Limit Atlas data and backup access to the operator,
and keep database command logging and profiling off for this database.

The app creates the `fpl_account` collection in the URI's database on first
use of **Connect FPL Account**. A single document uses MongoDB's default `_id`
index and keeps the pending sign-in and saved connection together for atomic
updates. Expired sign-ins are rejected and cleared when the account card next
loads. Disconnect deletes the document from Atlas without signing you out of
Premier League; any existing Atlas backups follow your configured retention.
Missing Atlas configuration disables account connection. An Atlas outage shows
an account-store error while public analysis and history remain available.

If upgrading from SQLite, disconnect on the old build first if it is still
running. Remove the `fpl_account:/app/account-data` service mount and the
top-level `fpl_account` volume declaration from your own Compose file. Keep
the `./reports:/app/reports` mount. Saved sign-ins are not migrated: connect
again after deploying. Once Atlas has passed the checks below, remove the
old credential-only volume if it exists. Use `docker volume ls` and
`docker volume inspect <old-volume>` to confirm the exact old Compose volume,
then `docker volume rm <old-volume>`. If you used a bind mount instead, remove
only the former account-data directory. Leave the report storage in place.

To check the deployment:

1. On the Docker host, build this checkout with `docker build -t fplgaffer:atlas .`.
   Set the Compose service's `image` to `fplgaffer:atlas` and keep the existing
   reports mount. With the private access policy and `.env` in place, run
   `docker compose up -d --force-recreate fplgaffer`.
2. Open the private HTTPS app. Choose **Connect FPL Account**, then **Open PL
   sign-in in a new tab**. Sign in on the PL tab and copy the full resulting
   address into the FPLGaffer form within 10 minutes. Submit **Verify Connection**.
   Expect **Connected** (or **Expiring soon** for short-lived access) and a
   **Last synced** time after the live squad read.
3. Restart the container (`docker compose restart fplgaffer`) and reload the app.
   Expect the connection and sync time to survive. Optionally, check in Atlas
   that `fplgaffer.fpl_account` contains one document by checking the collection
   count, without opening or sharing its contents.
4. After the renewal smoke test below, choose **Disconnect**. Expect
   **Disconnected** and **Connect FPL Account** (and the Atlas collection count
   to return to zero).
   Run a public analysis with the configured `FPL_TEAM_ID` and open an existing
   report from history. Both should still work.

Weekly analysis defaults to **Live account** when connected. It reads the
editable squad again for each report and compares holding with
[free and paid transfer bundles](docs/FREE_TRANSFERS.md) when eligibility and
finances can be verified. The weekly report also shows
[chip availability, scores and play/hold rationale](docs/CHIP_ADVICE.md),
including Free Hit and Wildcard scenarios when the inputs are sufficient.
Live reports stay in the app's private report
history. Optional AI commentary uses validated option IDs and football
projections without sending credentials, entry IDs or account finances.

**Wildcard Mode → Live account** compares holding the editable squad with a
rest-of-season rebuild and the ratings-based pick using verified selling
prices. The separate **Manual budget** workflow needs no FPL account or Team
ID. See [Live Wildcard](docs/LIVE_WILDCARD.md) for the forecast and replay.
Choose **Public Team ID** for deadline picks and hypothetical individual
replacements, with an explicit ID or the configured `FPL_TEAM_ID`. Public
reports show the snapshot details, your team, the requested replacement
options and the AI recommendation when available.
If live access fails, the app offers **Run with public snapshot** for transfers
or **Run with manual budget** for Wildcard.

#### Renewal and reconnect

Live analysis tries to renew access when it is within two minutes of known expiry
or has already expired, if PL issued a refresh token. It also allows one
refresh-and-retry when the live squad endpoint rejects the bearer credential.
**Expiring soon** means access is near expiry or renewal is due; check the card
for what the app can do next. **Last synced** refers to a successful live squad
read, so renewal by itself doesn't update it. **Reconnect needed** uses the
same sign-in flow as the initial connection. Public picks and report history
are available throughout.

On-demand renewal is the default. To opt in to scheduled renewal, set
`FPL_SCHEDULED_RENEWAL=1` in the same private configuration and run the
following command from the app directory. Schedule it from a single scheduler
outside Gunicorn, with the same Atlas database and OIDC settings as the web app:

```bash
python -m config.renew_fpl
```

The command runs once, makes no squad or AI requests, and exits nonzero on
failure. The scheduler and web workers share a MongoDB renewal claim.
Credential rotation and claim release are saved together with majority write
acknowledgment. If PL may have rotated a token but the save could not be
confirmed, let the store recover and reload. If access is still unconfirmed,
use **Reconnect**. An interrupted claim becomes **Reconnect needed** after
90 seconds; the app doesn't try to reuse the potentially spent token. No
refresh lifetime or perpetual session is guaranteed.

#### Deferred deployment renewal smoke test

1. Follow the private HTTPS and Atlas setup above. Connect using PL and run
   **Live account** analysis once. Note the **Last synced** time on the home page.
2. Leave the app idle until reloading the home page shows **Expiring soon**;
   the card tells you if PL didn't supply a refresh token. If PL doesn't supply
   an access expiry, run another live analysis after the original credential
   stops working to exercise the rejection path.
3. With **Live account** selected, run analysis. If PL supports renewal, expect
   a report labeled **Live account (editable squad)** without pasting a new
   callback, and a newer **Last synced** time. Restart the app and repeat a
   live run to verify it can use the persisted rotation. To check the optional
   scheduler, run `FPL_SCHEDULED_RENEWAL=1 python -m config.renew_fpl` once in the
   deployed app environment when renewal is due. Expect `FPL access renewed.`
   and an unchanged sync time until the next live analysis.
4. If PL issued no refresh token, let access expire and reload; expect
   **Reconnect needed**. If PL rejects renewal after issuing a refresh token,
   expect the same state and **Run with public snapshot** after the failed
   live run. Confirm public analysis and history still work, then reconnect
   via the normal PL flow and verify a new live report. Record only whether
   PL issued a refresh token and whether renewal succeeded. Neither provider
   behavior has been verified against a real sign-in for this phase.

---

## 🧩 Archived transfer example

This example shows the original transfer report format. Current reports label
the squad source and target gameweek, and their sections depend on the options
selected in the app.

```
============================================================
POSITIONAL MIN AND MAX RATINGS
============================================================
GKP: MAX=57.22, MIN=11.81
DEF: MAX=62.54, MIN=0.0
MID: MAX=81.09, MIN=4.09
FWD: MAX=100.0, MIN=5.32


============================================================
FPL TEAM ASSESSMENT
============================================================
Players sorted by performance score (lowest to highest)
BANK: £6.5m

+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Name       |   Rating | Pos   | Cost   |   Form |   Exp Pts |   Pts |   Mins |   Pts/m | Owned   | Chance of PLaying   | News   |
+============+==========+=======+========+========+===========+=======+========+=========+=========+=====================+========+
| Baleba     |    19.52 | MID   | £4.8m  |    0.8 |       0.3 |     8 |    352 |    1.67 | 2.3%    | High                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Verbruggen |    24.81 | GKP   | £4.4m  |    1.5 |       1   |    11 |    630 |    2.5  | 4.4%    | High                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| King       |    25.24 | MID   | £4.5m  |    1.5 |       1   |    12 |    467 |    2.67 | 4.0%    | High                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Konsa      |    26.85 | DEF   | £4.5m  |    3   |       3   |    16 |    515 |    3.56 | 10.4%   | 100%                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Watkins    |    35.85 | FWD   | £8.7m  |    3.5 |       3.5 |    20 |    598 |    2.3  | 9.2%    | High                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Wood       |    38.24 | FWD   | £7.4m  |    1.8 |       1.3 |    24 |    522 |    3.24 | 12.0%   | High                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Pickford   |    41.15 | GKP   | £5.5m  |    3   |       2.5 |    30 |    630 |    5.45 | 10.5%   | High                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Cullen     |    41.85 | MID   | £5.0m  |    4.2 |       4.2 |    37 |    590 |    7.4  | 2.0%    | High                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Iwobi      |    43.49 | MID   | £6.5m  |    5   |       4.5 |    30 |    541 |    4.62 | 1.6%    | High                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Mitchell   |    44.87 | DEF   | £5.0m  |    4.8 |       4.8 |    35 |    630 |    7    | 2.5%    | High                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Muñoz      |    49.22 | DEF   | £5.6m  |    4.2 |       4.2 |    36 |    630 |    6.43 | 12.6%   | High                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Senesi     |    52.24 | DEF   | £5.0m  |    5.2 |       5.2 |    46 |    617 |    9.2  | 25.1%   | High                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Alderete   |    52.44 | DEF   | £4.1m  |    7.5 |       7   |    39 |    577 |    9.51 | 6.9%    | High                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Semenyo    |    81.09 | MID   | £7.9m  |   10.8 |      10.8 |    66 |    630 |    8.35 | 59.7%   | High                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Haaland    |   100    | FWD   | £14.5m |   11.5 |      12   |    70 |    593 |    4.83 | 61.3%   | 100%                |        |
+------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+


============================================================
REPLACEMENT SUGGESTIONS FOR 1 PLAYERS
============================================================

============================================================
REPLACEMENT OPTIONS FOR: Baleba (MID, £4.8m, Rating: 19.52)
============================================================
+-------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Name        |   Rating | Pos   | Cost   |   Form |   Exp Pts |   Pts |   Mins |   Pts/m | Owned   | Chance of PLaying   | News   |
+=============+==========+=======+========+========+===========+=======+========+=========+=========+=====================+========+
| Sarr        |    54.18 | MID   | £6.5m  |    4.5 |       4.5 |    36 |    432 |    5.54 | 6.4%    | 100%                |        |
+-------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Ndiaye      |    54.07 | MID   | £6.5m  |    5   |       4.5 |    37 |    588 |    5.69 | 10.7%   | 100%                |        |
+-------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Gravenberch |    53.14 | MID   | £5.7m  |    7   |       8   |    37 |    540 |    6.49 | 6.0%    | 100%                |        |
+-------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
| Tonali      |    48.58 | MID   | £5.4m  |    3.8 |       4.3 |    23 |    605 |    4.26 | 1.4%    | 100%                |        |
+-------------+----------+-------+--------+--------+-----------+-------+--------+---------+---------+---------------------+--------+
1. Sarr - £1.7m more (Rating: 54.2)
2. Ndiaye - £1.7m more (Rating: 54.1)
3. Gravenberch - £0.9m more (Rating: 53.1)
4. Tonali - £0.6m more (Rating: 48.6)

============================================================
AI Response
============================================================
Baleba → Gravenberch (Liverpool, £5.7m) — higher form (7.0) and ep_next (8.0) with easier fixture difficulty (3) and
strong Liverpool support.
```

---

## 🧰 Tech Stack

- **Python 3.11 / Flask / Gunicorn**
- **scikit-learn** for player ratings and **PuLP/CBC** for Wildcard optimization
- **MongoDB Atlas** for the optional connected-account store
- **OpenCode Zen API**
- **dotenv** for environment management
- **tabulate** for text report tables
- **requests / FPL API** for player and team data

---

## 🏆 Credits

Developed by hutchyBop  
Data sourced from the [Official Fantasy Premier League API](https://fantasy.premierleague.com/api/)

---

### 💬 Feedback & Contributions

Pull requests and feature suggestions are welcome!  
If you’ve got ideas for improvements or new AI features, open an issue on GitHub.
See the [architecture reference](docs/ARCHITECTURE_REFERENCE.md) for the code
layout and [development guide](docs/AGENTS.md) for local validation.

---

**"Every manager needs a good Gaffer."** 🧤  
