# Auto Trading Bot

A small, safety-first execution server for MetaTrader 5 (MT5). It does **not** generate strategies or signals. It receives one validated order request at a time, checks risk, and either executes it, simulates it, or rejects it — with a clear reason.

Use it as the execution layer under your own strategy. Your strategy decides *what* to trade. Auto Trading Bot decides whether the order is allowed to reach the broker.

## What it does

- **Two explicit modes — no silent fallback**
  - `mock` (default): built-in simulator. No broker, no network account needed. Runs on macOS, Linux and Windows.
  - `mt5`: real MT5 terminal on Windows. Opt-in only. Requires explicit confirmation and `DRY_RUN=false`.
- **Fail-closed by design:** invalid config, missing token, closed market, no connection, hash collision or duplicate signal → the order is rejected and nothing is sent.
- **Risk gates before every order:**
  - API token (`X-API-Token`, min. 24 chars) on every route
  - Symbol allowlist (`ALLOWED_SYMBOLS`)
  - Stop-loss and take-profit in points, both required and > 0
  - Minimum reward/risk ratio (`MIN_RR`, default 1.5)
  - Position sizing from risk % (`RISK_PER_TRADE_PCT`, default 0.5%)
  - Absolute lot cap (`MAX_LOTS`, default 1.0) and max open positions (default 1)
  - Daily loss kill-switch (`MAX_DAILY_LOSS_PCT`, default 2.0%) with optional auto-flatten
  - US market calendar (weekends/holidays closed; unknown years fail closed)
  - Idempotency: a `signal_id` is executed only once; order comments are a stable SHA-256 hash of the `signal_id`
  - Demo-account guard: real-account execution is blocked unless explicitly confirmed
- **Audit trail:** every R:R evaluation and rejection is appended to a JSONL ledger (`rejeicoes/registo` → `REJECTION_LOG_FILE`). A startup warning tells you if `MIN_RR` is so high that no recent signal would pass.
- **Optional Telegram notifications** (trade executed / dry-run) via `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`. Silent when not configured.
- **Symbol aliases:** `USTEC` / `NAS100` / `USATECH` → `US100` on terminals that use that name.

## Architecture

```
Your strategy / scanner
        │  POST /execute_trade  {symbol, action, stop_loss, take_profit, signal_id, lots?}
        ▼
┌──────────────────────────────┐
│  execution_server.py (Flask) │── auth, allowlist, R:R gate, sizing, kill-switch
│                              │── calendar gate, idempotency (SQLite), audit ledger
└───────┬───────────────┬──────┘
        │ mock          │ mt5 (Windows only, opt-in)
        ▼               ▼
   mock_mt5.py      MetaTrader5 terminal (already logged in)
```

| File | Role |
|---|---|
| `execution_server.py` | HTTP API (`/status`, `/execute_trade`, `/close_all`, mock helpers), risk checks, order send |
| `config.py` | Validates the broker/dry-run/confirmation combination. Fails fast with the valid combination in the message |
| `risk_defaults.py` | Single source for risk defaults (`MIN_RR`, risk %, daily-loss %, lot cap) |
| `risk_gate.py` | Pure anomaly gate (daily loss, consecutive losses, volatility/spread spikes, stale data, drawdown) — importable library, not wired into the server by default |
| `trade_state.py` | SQLite idempotency store (WAL). Prevents duplicate execution of the same `signal_id` |
| `rejection_log.py` | Append-only JSONL ledger of R:R evaluations/rejections. Never raises |
| `rr_guard_warning.py` | Startup warning if `MIN_RR` would reject the whole recent distribution |
| `calendar_us.py` | US (NYSE) market calendar, fail-closed for unknown years |
| `symbol_alias.py` | Canonical symbol names (`USTEC` → `US100`, …) |
| `mock_mt5.py` | Simulator with MT5-compatible constants/API. Move prices with `/mock/move` to test SL/TP and the kill-switch |
| `telegram_notify.py` | Optional Telegram alerts (silent when unconfigured) |
| `start_bot.py` | Optional launcher: verifies the MT5 account is DEMO, then starts the server |
| `stop_bot.py` | Stops the bot via `bot.pid` (does not close positions) |
| `run_mac.sh` / `run_windows.ps1` | One-command simulator start; create `.venv` and `.api_token` for you |

No strategy code is included. No account numbers, servers, passwords, logs or backtest results are included. Everything personal lives only in your local `.env`.

## Quick start — simulator (no broker needed)

Requirements: Python 3.11+

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then edit .env (token + symbols)
./run_mac.sh                     # macOS/Linux — or: python execution_server.py
```

`run_mac.sh` / `run_windows.ps1` create a random `.api_token` (min. 24 chars) if `API_TOKEN` is not set, set `BROKER=mock` and `DRY_RUN=true`, and install dependencies.

Check the server:

```bash
TOKEN=$(cat .api_token)          # or the API_TOKEN from your .env
curl -H "X-API-Token: $TOKEN" http://127.0.0.1:5000/status
```

Send a simulated order (mock + `DRY_RUN=false`):

```bash
curl -X POST http://127.0.0.1:5000/execute_trade \
  -H "X-API-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"symbol":"US100","action":"BUY","stop_loss":40,"take_profit":150,"signal_id":"demo-1"}'
```

With `DRY_RUN=true` (default) the order is validated and **not** sent — you get `{"status":"dry_run", ...}`. Each `signal_id` runs once only; re-sending the same `signal_id` returns `409`.

Run the tests (simulator only, no MT5, no network):

```bash
python test_server.py
```

## MT5 mode (Windows, real/demo account)

MT5 only works on Windows with the MetaTrader 5 terminal installed and **already logged in** to your demo account. The server attaches to the running terminal; it never logs in with a password on your behalf in `mt5` mode (pins `MT5_ACCOUNT`/`MT5_SERVER` are optional safety checks).

```bash
pip install -r requirements-windows.txt
# .env must contain, explicitly:
#   BROKER=mt5
#   PHASE2_FORCE_SIMULATION=0
#   DRY_RUN=false
#   CONFIRM_REAL_BROKER=I_UNDERSTAND_REAL_TRADING
#   API_TOKEN=<at least 24 chars>
#   ALLOWED_SYMBOLS=<your broker symbols, comma-separated>
python execution_server.py
```

Guards in MT5 mode:

- Refuses to start unless `CONFIRM_REAL_BROKER=I_UNDERSTAND_REAL_TRADING` **and** `DRY_RUN=false` are set explicitly.
- Refuses to start if the attached account is not DEMO, unless `ALLOW_REAL_ACCOUNT=I_UNDERSTAND_REAL`.
- If you pin `MT5_ACCOUNT` / `MT5_SERVER` in `.env`, the server refuses to start when the terminal is attached to a different account/server.
- There is **no fallback** to the simulator. If MT5 is not installed or not reachable, the server exits.

> Never put real credentials in code. All secrets come from `.env` (see `.env.example`). `.env` is git-ignored.

## Configuration

Copy `.env.example` to `.env` and fill in your own values. The shell environment wins over `.env` in `config.py` (`load_dotenv(override=False)`), so you can force simulation for one run without editing the file.

| Variable | Default | Meaning |
|---|---|---|
| `BROKER` | `mock` | `mock` (simulator) or `mt5` (Windows terminal) |
| `DRY_RUN` | `true` | `true` = validate only, never send |
| `PHASE2_FORCE_SIMULATION` | `1` | `1` forces the simulator regardless of `BROKER` |
| `CONFIRM_REAL_BROKER` | — | Must be exactly `I_UNDERSTAND_REAL_TRADING` for `mt5` |
| `ALLOW_REAL_ACCOUNT` | — | Must be exactly `I_UNDERSTAND_REAL` to trade a non-demo account |
| `API_TOKEN` | — | Secret sent as `X-API-Token`. Min. 24 chars. Required |
| `ALLOWED_SYMBOLS` | — | Comma-separated allowlist, e.g. `US100,EURUSD`. Required |
| `ALLOWED_ORIGINS` | — | CORS origins. Empty = no cross-origin browser access |
| `HOST` / `PORT` | `127.0.0.1` / `5000` | Bind address. `0.0.0.0` requires `CONFIRM_PUBLIC_BIND=I_UNDERSTAND_PUBLIC_EXPOSURE` |
| `MIN_RR` | `1.5` | Minimum take-profit/stop-loss ratio |
| `RISK_PER_TRADE_PCT` | `0.5` | % of balance risked per trade |
| `MAX_DAILY_LOSS_PCT` | `2.0` | Daily-loss kill-switch (%) |
| `MAX_LOTS` | `1.0` | Absolute lot cap per order |
| `MAX_OPEN_POSITIONS` | `1` | Max simultaneous positions of this system |
| `AUTO_FLATTEN` | `false` | Close all positions when the kill-switch fires |
| `MT5_ACCOUNT` / `MT5_SERVER` | — | Optional pins: refuse to start on a different account/server |
| `MT5_PATH` | — | Optional path to `terminal64.exe` |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | — | Optional notifications. Empty = silent |
| `REJECTION_LOG_FILE` | `rejeicoes.jsonl` | Audit ledger path |
| `KILL_LOCK_FILE` | `kill_switch.lock.json` | Kill-switch state file |
| `PID_FILE` | `bot.pid` | Single-instance guard file |

### API

All routes require `X-API-Token`.

- `GET /status` — broker kind, dry-run, demo/real mode, kill-switch state, daily P&L, allowed symbols.
- `POST /execute_trade` — body: `{"symbol", "action": "BUY"|"SELL", "stop_loss", "take_profit", "signal_id", "lots"?}` (`stop_loss`/`take_profit` in **points**, both required). Returns the order summary, or a rejection with the reason (`400` invalid, `409` duplicate/max positions, `422` failed validation, `423` market closed / kill-switch, `503` no connection).
- `POST /close_all` — closes this system's positions (no-op under `DRY_RUN`).
- Mock only: `POST /mock/move` `{"symbol","points"}`, `POST /mock/reset`.

## Safety notes

- Defaults are safe: simulator + dry-run. Real execution needs three explicit opt-ins (`BROKER=mt5`, `PHASE2_FORCE_SIMULATION=0`, `DRY_RUN=false`) plus the confirmation string.
- Keep the server on `127.0.0.1`. Do not expose it to the internet without a VPN/firewall and a strong token.
- The US calendar knows 2026–2027. For other years it fails closed — extend `calendar_us.py` for your market.
- This is execution infrastructure, not financial advice. Test in the simulator and on a demo account first.

## License

MIT — see `LICENSE` if present, otherwise treat as MIT for reuse with attribution. Replace this line with your chosen license before publishing.
