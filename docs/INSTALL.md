# Installation and operations

## Requirements

- Docker 24+ with Compose v2, **or** Python 3.13 and PostgreSQL 16 for a local install.
- For live market data (optional): a Zerodha Kite Connect app with its API key and secret. The historical data API is included in the Kite Connect subscription.

## Docker (recommended)

```bash
cp .env.example .env
```

Edit `.env` before starting:

- set `POSTGRES_PASSWORD`, `API_VIEWER_TOKEN` and `API_OPERATOR_TOKEN` to long random values, for example `openssl rand -hex 32`;
- leave `BROKER_ORDER_EXECUTION_ENABLED=false`. Startup refuses anything else.

Then:

```bash
docker compose up -d --build       # postgres → migrate → backend + worker
docker compose ps                  # backend should be "healthy"
curl localhost:8000/api/v1/system/health
```

Optional Redis: `docker compose --profile redis up -d`.

The API documentation is at http://localhost:8000/docs.

> In the build environment used for this release, Docker Hub was not reachable, so the images were not built there. The same commands — `alembic upgrade head`, `uvicorn app.main:create_app --factory`, `python -m app.worker` — were run natively against PostgreSQL 16 and exercised end to end.

### Shutdown

```bash
docker compose stop            # graceful: the worker finishes its current backtest (up to 10 min)
docker compose down            # removes containers; the pgdata volume (your data) is kept
docker compose down -v         # ALSO deletes the database volume; only if you mean it
```

To stop new signals without stopping services, use `POST /api/v1/system/pause`, and `/resume` with `{"confirmation":"RESUME"}` to restart them.

### Backups

```bash
./scripts/backup.sh                          # writes backups/algo_YYYYMMDD_HHMMSS.dump
./scripts/restore.sh backups/<file>.dump     # stops the API and worker, restores, restarts them
```

Schedule `backup.sh` daily (for example with cron on the host) and copy `backups/` off the machine.

### Upgrades

```bash
git pull && docker compose up -d --build   # the migrate service applies new migrations first
```

## Local install (without Docker)

```bash
cd backend
python3.13 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
createdb algo
export DATABASE_URL=postgresql+psycopg://USER:PASS@localhost:5432/algo
export API_VIEWER_TOKEN=... API_OPERATOR_TOKEN=...
alembic upgrade head
uvicorn app.main:create_app --factory --port 8000     # terminal 1
python -m app.worker                                  # terminal 2
```

### Running the tests

The tests need a **disposable** PostgreSQL database. They drop and recreate its schema.

```bash
createdb algo_test
export TEST_DATABASE_URL=postgresql+psycopg://USER:PASS@localhost:5432/algo_test
pytest --cov=app          # 309 tests; about 2.5 minutes
```

Without `TEST_DATABASE_URL`, the database tests are skipped and the rest still run.

## Connecting Zerodha Kite (market data only)

1. In `.env`, set `KITE_DATA_PROVIDER_ENABLED=true`, `KITE_API_KEY` and `KITE_API_SECRET`, then restart the backend.
2. `GET /api/v1/providers/kite/login-url`, open it, and log in to Kite.
3. Kite redirects to your app's redirect URL with `request_token=…`. Send it to `POST /api/v1/providers/kite/connect` with `{"request_token":"…"}`. The exchange happens on the server, and the access token stays there.
4. Fill session memory: `POST /api/v1/providers/kite/sync` with `{"instrument":"NIFTY","timeframe":"15m","days":60}`. Repeat for each instrument and timeframe you use.
5. `GET /api/v1/market/status` should show `live_ready: true`. That means 14 complete sessions plus enough warm-up bars.
6. To paper trade live: switch to LIVE mode and create a `kind: "live"` paper session (see the user guide). The live pipeline runs inside the backend process, which holds the Kite session. Run **one** backend instance; multiple API workers would each open their own Kite stream.

Kite access tokens expire daily, and the session is invalidated if you log in to Kite elsewhere. The platform detects expiry and reports `session_expired`; repeat steps 2–3.

## Exchange calendar maintenance

`backend/app/data/calendar_data/nse_cm.json` holds verified NSE holidays and session hours for **2026 only**.

- **Before 1 January 2027:** add the 2027 holiday circular and append `2027` to `covered_years`. Otherwise LIVE readiness fails closed, which is intended.
- **Earlier years:** add them the same way to get exact gap detection and split coverage for historical research.
- **Session-hour changes:** add a new entry to `regimes` with its effective date.
