# Running the platform every trading day

This guide covers setting the platform up once on your own computer, then the few minutes it needs each trading day for live **paper** trading on the Zerodha Kite feed.

> Paper trading only. The platform watches the live market, opens and manages **simulated** trades, and records them. It never sends an order to Zerodha. See section 7.

## 1. Where the project lives

The project is a folder called `index-algo-platform`. You get it onto your computer in one of two ways:

- **From GitHub** (recommended, so updates are a `git pull`):

  ```bash
  cd %USERPROFILE%          # Windows (Command Prompt); on Mac/Linux: cd ~
  git clone https://github.com/Mahesh51121/index-algo-platform.git
  ```

  It ends up in `C:\Users\<you>\index-algo-platform` on Windows, or `~/index-algo-platform` on Mac and Linux.
- **From the zip** sent in chat: unzip it into the same place.

Everything below is run from inside that folder.

What's inside:

| Folder | Contents |
|---|---|
| `backend/` | Python server: data, analysis, backtests, paper trading |
| `frontend/` | The dashboard |
| `docs/` | Design, API, install and user guides (this file too) |
| `scripts/` | Database backup and restore |
| `.env.example` | Settings template; your own settings go in `.env` |

Your data (candles, signals, trades) lives in a Docker volume named `pgdata`, not in this folder. Deleting the folder does not delete the data; `docker compose down -v` does.

## 2. One-time setup

**On Windows, the quick way:** double-click `scripts\windows\start-platform.cmd` (or a copy of it on your Desktop). It checks for Git and Docker Desktop and offers to install them. It then clones or updates the code into `%USERPROFILE%\index-algo-platform`, creates `.env` with random passwords and tokens, asks for your Kite API key and secret (you can skip them), starts everything and opens the dashboard. It prints your operator token on the first run. Run the same file any time to update and restart. Sections 2.1 to 2.4 below are the manual equivalent.

### 2.1 Install

1. **Docker Desktop** (Windows or Mac) from docker.com. On Windows, accept the WSL 2 option when asked. Start it once and wait until it says it is running.
2. **Git** from git-scm.com (only needed for the GitHub route).
3. In Docker Desktop → Settings → General, turn on **Start Docker Desktop when you sign in**.

### 2.2 Create a Kite Connect app

1. Sign in at https://developers.kite.trade with your Zerodha account and create an app. Kite Connect market data is a paid subscription (₹500 per month when last checked).
2. Set the app's **Redirect URL** to:

   ```
   http://127.0.0.1:8080/api/v1/providers/kite/callback
   ```

   (Change `8080` if you change `FRONTEND_PORT`.) This is where Kite sends you after you log in each morning.
3. Note the app's **API key** and **API secret**.

A static IP is **not** needed for this platform: Zerodha requires one only for placing orders, and market data and the WebSocket feed work from any IP.

### 2.3 Create `.env`

Copy the template (`copy .env.example .env` on Windows, `cp .env.example .env` elsewhere) and open `.env` in a text editor. Change these lines:

```ini
# Mode for live paper trading
APP_MODE=LIVE
LIVE_MARKET_DATA_ENABLED=true

# Zerodha Kite (stays on your computer; never shared with the browser)
KITE_DATA_PROVIDER_ENABLED=true
KITE_API_KEY=your_api_key_from_developers.kite.trade
KITE_API_SECRET=your_api_secret_from_developers.kite.trade
KITE_ACCESS_TOKEN=

# Database password and dashboard sign-in tokens: long random values
POSTGRES_PASSWORD=...
API_VIEWER_TOKEN=...
API_OPERATOR_TOKEN=...
```

- Leave `KITE_ACCESS_TOKEN` empty. You get a fresh one each morning by logging in from the dashboard (section 3).
- Leave `BROKER_ORDER_EXECUTION_ENABLED=false`. Startup refuses any other value.
- To make a random value, run one of these and paste the output:

  ```bash
  python -c "import secrets; print(secrets.token_hex(32))"
  ```

  ```powershell
  -join ((1..32) | ForEach-Object { '{0:x2}' -f (Get-Random -Maximum 256) })
  ```

- Keep the operator token somewhere safe (a password manager). You type it into the dashboard to sign in.
- `.env` is listed in `.gitignore`, so git never uploads it. Never paste its contents into chats, emails or screenshots.

To research with stored history instead (backtests, replays), set `APP_MODE=TEST` and `LIVE_MARKET_DATA_ENABLED=false`; you can also switch modes from the dashboard band.

### 2.4 Start it

```bash
docker compose up -d --build
```

The first build takes several minutes. Then open http://127.0.0.1:8080 and sign in with the operator token. Containers restart on their own after a reboot, as long as Docker Desktop starts.

### 2.5 Load history (first time only)

1. On **Overview → Zerodha Kite**, choose **Log in to Kite** and complete the login in the new tab (section 3 explains the screens).
2. Choose NIFTY, 15m, **60** days and **Sync history**. Repeat for BANKNIFTY 15m. (Relative strength needs both indices.) Do the same for any other timeframe you plan to trade.
3. The table at the top of Overview should show **Ready** for those series: at least 14 complete trading sessions plus indicator warm-up.

### 2.6 Choose and start a live paper session

1. **Backtesting:** run the configuration you want to test on history. Check the trade count, drawdown and monthly results, not only the P&L. Use **Validate parameters** to check that the choice is not fragile.
2. **Paper trading → Start a live paper session** (this form appears in LIVE mode): pick that backtest and choose **Start live session**. It uses exactly the tested, hashed configuration. Kite must be connected.

The session stays active from day to day until you stop it.

## 3. Every trading day

Total time: about two minutes, before 09:15 IST.

| When | What | Where |
|---|---|---|
| Before 09:00 | Make sure the computer is on, awake and online, and Docker Desktop is running | — |
| Before 09:10 | Open http://127.0.0.1:8080 and sign in with the operator token | Browser |
| Before 09:10 | **Log in to Kite** (below) | Overview |
| 09:15 to 15:30 | Leave it running. Check in when you like | Paper trading, Signals |
| After 15:40 | Review the day | Trade log, Paper trading |

### Logging in to Kite each morning

Kite access tokens expire every morning (around 06:00) and whenever you log in to Kite somewhere else with the same app, so this is needed once per trading day:

1. **Overview → Zerodha Kite → Log in to Kite.** A Kite tab opens.
2. Enter your Zerodha user ID, password and the 2FA code (TOTP or app), as on kite.zerodha.com.
3. The tab shows **Connected to Kite**. Close it.
4. Back on Overview, within a minute the Kite status reads *connected*, with a line listing what it fetched. Behind the scenes the backend:
   - fills in any candles missed since your last run (up to 10 days back);
   - in LIVE mode with an active live paper session, restarts the live feed with the new session.

If the Kite tab says *could not be completed automatically*, copy the request token it shows, paste it into **Or paste a request_token** on Overview, and press **Connect**. The same catch-up then runs.

### During the day

- **The band at the top** shows LIVE, the Kite state, market open or closed, and the age of the newest candle. During market hours the newest 15m candle should never be more than about 15 minutes old.
- **Paper trading** shows open positions with their current stop, targets and unrealised P&L, and an event timeline (entries, stop moves, targets, exits). It updates live.
- **Signals** lists each research signal with its reasons; *Combined* signals are the ones the paper session trades.
- **Pause** on the session stops new entries but keeps managing open positions. Intraday positions are always closed at the session end.

### After the close

- **Trade log** lists every paper trade with entry, stops, exit, the reason it closed and P&L after modelled costs. Filter to *Live paper* and today's date, then **Export CSV** if you keep your own records.
- **Reports → TEST vs paper** compares the live paper results with the backtest they came from. Large differences are worth investigating before trusting a configuration.

### Shutting down

You don't need to stop anything overnight. If you do:

```bash
docker compose stop        # stops everything; data is kept
docker compose start       # next morning, then log in to Kite as usual
```

## 4. Weekly and occasional tasks

| Task | How |
|---|---|
| Back up the database | `./scripts/backup.sh` (Git Bash or WSL on Windows). Copy `backups/` somewhere else. |
| Update the code | `git pull`, then `docker compose up -d --build`. Migrations run automatically. |
| After a long break (more than about 10 trading days) | Before trading, run **Sync history** with enough days to cover the gap, so the 14-session check passes. |
| Before 1 January 2027 | Add the 2027 NSE holiday list (see `INSTALL.md` → Exchange calendar maintenance). Until then, LIVE readiness refuses 2027 dates on purpose. |

## 5. When something looks wrong

| You see | Likely cause | Fix |
|---|---|---|
| Kite status *session expired* | New day, or you logged in to Kite elsewhere with this app | Log in to Kite again from Overview |
| Kite tab: *Kite login failed* | Wrong API secret in `.env`, or the request token was already used | Check `.env`, restart with `docker compose up -d`, log in again |
| No paper entries at all, and Overview shows **Not ready** (hover it for the reason) | Fewer than 14 complete sessions stored, or not enough warm-up | Overview → Sync history with 60 days |
| Newest candle is old during market hours | Computer slept, network dropped, or Kite session ended | Wake the machine, check the network, log in to Kite again. Missed candles are fetched at the next login. |
| Dashboard won't load | Docker Desktop not running | Start Docker Desktop, then `docker compose ps` |
| Anything else | | `docker compose logs backend --tail 200` shows the backend's log. Tokens and secrets are redacted in it. |

## 6. Kite settings reference

| Setting | Value | Notes |
|---|---|---|
| `KITE_DATA_PROVIDER_ENABLED` | `true` | Turns on the Kite integration |
| `KITE_API_KEY` | from developers.kite.trade | Public part; appears in the login URL |
| `KITE_API_SECRET` | from developers.kite.trade | Secret; only ever in `.env` |
| `KITE_ACCESS_TOKEN` | empty | Optional. A token pasted here is used at startup but still expires the next morning, so the dashboard login is simpler. |
| Redirect URL (in the Kite app) | `http://127.0.0.1:8080/api/v1/providers/kite/callback` | Must match exactly, including the port |

## 7. About real-money orders

This version deliberately cannot place orders: there is no order code, the Kite client is locked to read-only calls, and startup fails if order execution is turned on. That was a requirement of the original specification.

Run live paper trading for a while and judge it on the Trade log and the TEST-vs-paper report first. If you then want automated real orders, that is a separate, larger piece of work. Section "Real-money execution" in `STATUS.md` lists what it would involve, including Zerodha's and the exchanges' rules for retail algorithmic trading (a registered static IP for order placement, order-rate limits and an algo identifier).
