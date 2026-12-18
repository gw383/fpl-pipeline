# Fantasy Premier League Data Pipeline

[![CI](https://github.com/gw383/fpl-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/gw383/fpl-pipeline/actions/workflows/ci.yml)

An end-to-end data engineering project that ingests Fantasy Premier League (FPL) data from the public API, models it into a tested dimensional warehouse, projects every player's expected points for the weeks ahead, and serves it all through an interactive analytics dashboard.

I built this to work through the problems a real data pipeline has to solve — incremental ingestion, idempotent loads, orchestration, data modelling and testing — on a dataset I genuinely care about, which gave me a familiar "business problem" to reason about while developing my engineering and analytical skills.

![Architecture](docs/architecture.png)

## Highlights

- **Incremental, idempotent ingestion** — only gameweeks that are new or still being corrected by FPL are re-fetched; every partition is replaced inside a single transaction, so reruns and overlapping runs can never duplicate or lose data.
- **Layered dbt project** — `raw → stg → analytics`, 22 models with documentation and data tests (keys, relationships, accepted values), an incremental fact table and reusable macros.
- **An expected-points projection model** — team attack/defence ratings, opponent-adjusted open-play xG/xA rates with shrinkage, penalties modelled as a role for designated takers, priors from previous seasons and prices, and a minutes model that uses team sheets to tell injuries from being dropped combine into predicted FPL points for every fixture. It is **backtested** against actual points and beats form-based baselines. [Methodology and results →](docs/rating_methodology.md)
- **A serving layer for the dashboard** — after each run the pipeline exports the analytics tables the dashboard reads into one small SQLite file. The dashboard queries that file, so a page view never waits on the warehouse.
- **Separate dev and live environments** — the hosted site has a dev copy with its own database and its own data file, so a change to the ingestion, the dbt models or the projection model can be run end to end and checked before the live site's data changes. One setting switches all of it.
- **Orchestrated with Airflow in Docker**, plus one-click desktop launchers.
- **Six-page Streamlit dashboard** — player deep dives, head-to-head comparisons, team form, leaderboards and a personal FPL squad view.
- **CI** — linting, unit tests and `dbt parse` on every push.

## Tech stack

| Layer | Technology |
|---|---|
| Ingestion | Python (requests, pandas, SQLAlchemy) |
| Storage | Microsoft SQL Server (warehouse), SQLite (the dashboard's data file) |
| Transformation & testing | dbt (dbt-sqlserver, dbt_utils) |
| Modelling | Python (pandas, NumPy): projection model and backtest |
| Orchestration | Apache Airflow 3 on Docker Compose |
| Reporting | Streamlit, Plotly |
| Quality | pytest, Ruff, GitHub Actions |

## How it works

```mermaid
flowchart LR
    api([FPL API]) -->|extraction/ingest.py| raw[(raw)]
    raw -->|dbt views| stg[(stg)]
    stg -->|dbt tables + tests| analytics[(analytics)]
    analytics -->|projections/run.py| proj[(player_rating<br/>player_projection)]
    analytics -->|serving/export_data.py| file[(data file<br/>SQLite)]
    proj --> file
    file --> dash([Streamlit dashboard])
    airflow{{"Airflow: ingest → dbt build → project → export"}} -. orchestrates .-> raw
```

**1. Extraction** ([`extraction/`](extraction)) pulls six endpoints: `bootstrap-static` (players, teams, positions, gameweeks), `fixtures`, per-gameweek live stats, and — for configured managers plus any looked up in the dashboard — profiles, gameweek picks and transfers. It also loads goal events from the Premier League's match API (premierleague.com), the only source that says which goals were penalties, and every match's team sheet (starting eleven and named bench), which says whether a player who didn't play was left on the bench or wasn't in the squad at all; player and team codes match FPL's, so the two join directly. Once a season it loads every player's previous Premier League seasons (FPL's `element-summary` history), plus the previous two seasons' goal events, for the model's history prior.

- Live stats are loaded **incrementally**: a gameweek is only re-fetched if it is new, not yet marked `data_checked` by FPL, or one of the two most recent gameweeks (a grace window for late stat corrections).
- Season-partitioned tables are replaced with a **delete-and-insert inside one transaction**; manager tables are replaced one manager at a time, the same way.
- A pooled HTTP session retries transient API failures with back-off; `pyodbc`'s `fast_executemany` batches inserts.

**2. Transformation** ([`transformation/`](transformation)) is a dbt project:

- `stg_*` views restrict each raw table to the current season (via a `seasons` seed and the `join_current_season` macro) and standardise names and types.
- `analytics` builds dimensions (`players`, `teams`, `gameweeks`) and facts (`fixtures`, `player_stats`, `player_points`, `team_gameweek_stats`, `team_fixture_results`, manager tables).
- `player_points` re-implements FPL's scoring rules per category and is **incremental**, rebuilding only recent gameweeks.

See [docs/data_model.md](docs/data_model.md) for the lineage and schema diagrams.

**3. Projection model** ([`projections/`](projections)) predicts every player's FPL points for each fixture in the next five gameweeks and writes `player_rating`, `player_projection` and `team_rating` back to the warehouse, plus `player_gameweek_expected` (what it expected from each player in every gameweek already under way, for expected-vs-actual on the team sheet). The model is pure pandas/NumPy with unit tests, and the same code powers a point-in-time **backtest** (`python projections/backtest.py`). See the [methodology](docs/rating_methodology.md).

**4. Serving** ([`serving/`](serving)) is the last step of every run. `export_data.py` copies the analytics tables the dashboard reads into one SQLite file (`serving/data/fpl_serving.sqlite`), and `--publish` pushes a gzipped copy to the repository's `data` branch for the hosted dashboard to download. The data only changes when the pipeline runs, so there is no reason for a page view to query the warehouse.

**5. Orchestration** ([`airflow/`](airflow)) runs the daily DAG `ingest → dbt deps → dbt build → project → export` in Docker; `dbt build` interleaves tests with models so bad data stops downstream builds. The containers reach the host's SQL Server via `host.docker.internal`.

**6. Dashboard** ([`dashboard/`](dashboard)) is a multi-page Streamlit site with top navigation. It reads the data file: the local one if the pipeline has run here, otherwise the published one (so a fresh clone can run the dashboard with no database at all). Only the My Team page touches the warehouse, to look up a manager who isn't in the file yet.

| Page | What it shows |
|---|---|
| Home | Best XI for any metric on a pitch view, fixture-difficulty grid, latest news, top-rated players, differentials |
| Players | Expected-points breakdown, stats ranked within position, points breakdown, radar, minutes, trend, actual vs expected, next 5 fixtures |
| Compare | Two player profiles side by side |
| Teams | Results over a chosen range ranked against the league, form guide, scorers and xG/xA/xGA per match |
| Rankings | Sortable, searchable expected-points table per position: next gameweek, next five, minutes, where the points come from, points per £m |
| My Team | Any manager's squad with expected points, captaincy, bench, budget and transfers. Enter an FPL ID: saved managers load straight from the data file, new ones are fetched from the API, ingested and shown |

## Development and live environments

The hosted site runs twice: the live one people use, and a dev copy for trying changes. They share the code and the database server, but nothing that holds data.

| | Live | Dev |
|---|---|---|
| Git branch | `main` | `dev` |
| Warehouse | `fpl` | `fpl_dev` |
| Dashboard data file | published to the `data` branch | published to the `data-dev` branch |
| Refreshed | every morning, by the scheduled job | on demand, when there is a change to test |

```mermaid
flowchart LR
    devbranch[dev branch] -->|"run_pipeline.py --env dev"| devdb[(fpl_dev)]
    devdb --> devfile[data-dev branch]
    devfile --> devsite([dev site])
    devbranch -->|merge when happy| mainbranch[main branch]
    mainbranch -->|daily scheduled run| livedb[(fpl)]
    livedb --> livefile[data branch]
    livefile --> livesite([live site])
```

A single setting, `FPL_ENV` (or `python run_pipeline.py --env dev` for one run), selects the environment for every step at once. Extraction, dbt, the projection model, the export and the dashboard all work out their database and data file from it ([`extraction/environment.py`](extraction/environment.py)), so they can't end up pointing at different places.

A change moves through like this:

1. Work on the `dev` branch and run the pipeline with `--env dev`. That rebuilds the dev warehouse with the new code and publishes the dev data file.
2. Check the result on the dev site, which labels itself so it can't be mistaken for the live one.
3. Merge `dev` into `main`. The live site picks up the code straight away, and the next scheduled run rebuilds the live data with it.

Three guards keep the two apart:

- On any branch other than `main`, the pipeline won't start until it is told which environment to update, so unfinished work can't rewrite the live data by default.
- Every data file records the environment it was exported from, and publishing refuses to push it to the other environment's branch.
- The dev database can't be set to the same database as the live one.

Setting it up is covered in [docs/deployment.md](docs/deployment.md#a-test-version-with-its-own-data).

## Project structure

```
├── extraction/          Python ingestion (one module per API area) + entry point ingest.py
├── transformation/      dbt project: models/{staging,analytics}, macros, seeds, analyses
├── projections/         Expected-points model (model.py), backtest, and run.py to write it to the warehouse
├── serving/             Export of the dashboard's data file (export_data.py) and its publishing (publish_data.py)
├── airflow/             Dockerfile, docker-compose.yaml, dags/, dbt profile for the containers
├── dashboard/           Streamlit app: app.py (entry point), views/, queries/, components/, charts/
├── launchers/           Tkinter desktop launchers (+ PyInstaller specs)
├── tests/               pytest unit tests for extraction, the projection model, the data file and every dashboard query
└── docs/                Architecture, data model and rating methodology
```

## Getting started

### Prerequisites

- Python 3.11+
- SQL Server (Express or Developer edition is fine) with an empty database named `FPL`
- [Microsoft ODBC Driver 18 for SQL Server](https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server)
- Docker Desktop (only for the Airflow orchestration)

### 1. Install

```bash
git clone https://github.com/gw383/fpl-pipeline.git
cd fpl-pipeline
python -m venv venv
venv\Scripts\activate            # macOS/Linux: source venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
copy .env.example .env            # macOS/Linux: cp; then edit the values
```

### 2. Load data

```bash
python extraction/check_connection.py     # confirm the database is reachable
python extraction/ingest.py               # --refetch-all reloads every gameweek
```

### 3. Build the warehouse

```bash
# copy transformation/profiles.example.yml to ~/.dbt/profiles.yml and adjust
cd transformation
dbt deps
dbt build
cd ..
python projections/run.py     # expected points -> analytics.player_rating
python serving/export_data.py # the dashboard's data file -> serving/data/
```

Or all of it in one go (extract, dbt, model, data file), which is also what the scheduled cloud job runs:

```bash
python run_pipeline.py
```

### 4. Run the dashboard

```bash
cd dashboard
streamlit run app.py
```

It reads `serving/data/fpl_serving.sqlite`. If that doesn't exist (you haven't run the pipeline here), it downloads the published copy instead, so this step works on its own in a fresh clone.

### 5. Plan transfers (optional)

[`projections/plan.py`](projections/plan.py) uses the same projections to pick a squad. It prints the plan and writes nothing to the warehouse:

```bash
# Wildcard / new team: best 15 over the next 8 gameweeks, on your own budget
python projections/plan.py wildcard --manager <your FPL ID> --horizon 8

# Week to week: best use of your free transfer(s) over the next 4 gameweeks
python projections/plan.py transfers --manager <your FPL ID> --free-transfers 1
```

Later gameweeks are discounted (`--discount`, default 0.9 for a wildcard, 0.85 for transfers). `--assume-fit` treats flagged players as fit, `--exclude` rules players out, and `--csv` saves the squad. The squad is chosen with an integer programme (SciPy): 2/5/5/3, at most three per club, within budget, and the best eleven and captain every week.

### Hosting it as a website

The dashboard can run on Streamlit Community Cloud with an Azure SQL database, refreshed daily by GitHub Actions, all on free tiers. [docs/deployment.md](docs/deployment.md) walks through it step by step.

It runs as two environments, live and dev, each with its own database and data file: see [Development and live environments](#development-and-live-environments).

### Orchestrating with Airflow (optional)

```bash
cd airflow
copy .env.example .env            # SQL login + Fernet key
docker compose up -d
```

Open http://localhost:8080 and trigger `fpl_pipeline`, or use the desktop launcher (`launchers/pipeline_launcher.py`, buildable to an .exe with PyInstaller).

### Configuration

| Variable | Default | Purpose |
|---|---|---|
| `FPL_DB_SERVER` / `FPL_DB_NAME` | `localhost` / `FPL` | Database location |
| `FPL_DB_USER` / `FPL_DB_PASSWORD` | *(empty)* | SQL login; leave the user empty for Windows authentication |
| `FPL_ENV` | `live` | `dev` switches the pipeline and dashboard to the dev database and the dev data file (`run_pipeline.py --env dev` sets it for one run) |
| `FPL_DB_NAME_DEV` | `<FPL_DB_NAME>_dev` | Name of the dev database |
| `FPL_DB_PORT` | `1433` | Database port |
| `FPL_DB_DRIVER` | `odbc` | `odbc` (Microsoft ODBC Driver 18) or `pymssql` (no ODBC driver; used by the hosted dashboard) |
| `FPL_DB_TRUST_CERT` | `yes` | Accept the server's certificate unchecked (a local self-signed one); `no` for Azure SQL |
| `FPL_SEASON` | `2026-27` | Season label on raw rows — must exist in `seeds/seasons.csv` |
| `FPL_ENTRY_IDS` | `146897,194625` | FPL managers always ingested (managers looked up on the dashboard are added automatically) |
| `FPL_MY_ENTRY_ID` | `194625` | Manager the My Team page opens on |
| `FPL_DATA_FILE` | *(unset)* | Data file for the dashboard to read, instead of `serving/data/fpl_serving.sqlite` |
| `FPL_DATA_URL` | *(unset)* | Gzipped data file to download instead (defaults to this repository's `data` branch when there is no local file) |
| `FPL_PUBLISH_DATA` | *(unset)* | `1` makes `serving/export_data.py` publish after exporting, like `--publish` |
| `FPL_DATA_REMOTE` | *(unset)* | Git remote to publish the data file to, instead of this checkout's `origin` |

At the start of a new season, add a row to `transformation/seeds/seasons.csv`, update `FPL_SEASON`, and add any promoted clubs to `seeds/team_branding.csv`.

## Testing

```bash
pytest            # unit tests (no database needed), including every dashboard query against a sample data file
python projections/backtest.py   # how well the model predicted past gameweeks
ruff check .      # lint
cd transformation && dbt test   # data tests against the warehouse
```

## Engineering notes

- **Docker → host SQL Server.** Airflow runs in containers while SQL Server runs on the host, so the containers connect over `host.docker.internal` with a SQL login, while local runs can use Windows authentication — both driven by the same environment variables.
- **Idempotency under concurrency.** A delete-then-append load that isn't atomic can duplicate a partition if two runs overlap (say, the scheduled run and a manual trigger). Each partition is now replaced inside one transaction and the DAG allows only one active run.
- **Late data corrections.** FPL can revise a finished gameweek's stats for a day or two; the ingestion grace window and the `player_points` lookback exist so those corrections are always picked up.
- **Double gameweeks.** The live endpoint returns one combined row per player per gameweek, so double gameweeks can't be split by match; the models flag them rather than guess.
- **Serving from a file, not the warehouse.** The hosted dashboard first queried Azure SQL on every page view, from servers on another continent, against a serverless database that pauses when idle: slow at best and a minute's wait at worst. The data changes once a day, so the pipeline now exports it to a SQLite file that the dashboard downloads and queries locally. The queries stayed SQL (ported from T-SQL to SQLite and tested against a sample file), and the warehouse only has to be awake while the pipeline runs.
- **Testing data changes without touching live.** A second copy of the site on a `dev` branch was enough to preview a layout change, but it read the same database and data file as the live site, so the only way to see a new model's numbers on a page was to overwrite the live ones. The pipeline now has a dev environment with its own database and data file. The risk with two environments is a run that mixes them (extracting into one database and building dbt in the other) or updates the wrong one, so a single setting drives every step, the dbt profile applies the same rule as the Python code with a test that checks they agree, and the pipeline asks which environment to update whenever it isn't on `main`.
- **On-demand ingestion.** The My Team page can pull in any manager by ID. It reuses the extraction code rather than a second copy, replaces only that manager's rows in one transaction, and the manager models are dbt *views*, so the new data appears in the warehouse without waiting for a dbt run. The page reads that manager from the warehouse until the next run adds them to the data file. Looked-up managers are then refreshed by the daily pipeline.
- **Season boundaries.** "Current season" is resolved from the `seasons` seed by date, so the whole warehouse rolls over by adding one row.

## Future improvements

- Team-level history (last season's team xG) as a prior for team ratings, alongside squad prices
- Snapshotting player news so historical absences can be explained
- Alerting on failed runs and data-freshness checks

## License

[MIT](LICENSE)
