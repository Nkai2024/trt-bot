# ⚡ TRT BOT — True Reversal Trader

A crypto-futures **signal** bot. It scans OKX USDT-margined perpetual swaps using public market data,
detects liquidity-sweep reversals confirmed by market structure, scores them, sizes them by risk, and
alerts you on Telegram. It paper-trades every signal and backtests on real OKX history.

> **No live trading.** This release never places orders and never asks for exchange API keys.
> Signals are not financial advice. No strategy result is claimed: performance comes only from
> your own backtests and at least 100 completed paper trades.

---

## 1. Architecture

```
backend/app/
  okx/client.py        OKX API V5 public client: rate limits, retries, time sync, candle validation
  strategy/series.py   causal indicators (EMA, RSI, ATR, volume SMA) + swing pivots
  strategy/engine.py   TRUE REVERSAL detection + scoring (same code live and in backtests)
  strategy/trade.py    trade lifecycle: fills, TP1/2/3, break-even, stop, invalidation, fees, funding
  scanner.py           scan loop, market filters, signal issuing, tracker, offline watchdog
  risk.py              position sizing, daily limits, kill switch
  telegram.py          alert formatting + Telegram Bot API
  backtest.py          historical simulation on OKX candles (cached in the DB)
  analytics.py         win rate, PF, expectancy, drawdown, breakdowns
  main.py              FastAPI REST + WebSocket, serves the built dashboard
frontend/              React + TypeScript + Tailwind dashboard (Vite)
```

Database: PostgreSQL (Docker) or SQLite (local dev). Tables: settings, secrets (encrypted),
signals, signal_events, paper_trades, scanner_snapshots, app_state, candle_cache, backtest_runs.

OKX endpoints used: `market/tickers`, `market/candles`, `market/history-candles`,
`public/instruments`, `public/funding-rate`, `public/funding-rate-history`,
`public/open-interest`, `public/time`.

## 2. Strategy (exact rules the code applies)

All decisions use **completed candles only** (OKX `confirm=1`). Short setups are the exact mirror of longs.
Default timeframes: 4H major, 1H trend, 15m setup, 5m entry (changeable in Settings).

Long (short = mirror):
1. **Prior bearish structure**: lower highs and lower lows, or price below the slow EMA, before the sweep.
2. **Liquidity sweep**: a 15m candle trades below a confirmed, still-untouched swing low…
3. …and a candle closes back above it within `reclaim_bars`. (Sweep low = the lowest point.)
4. **Rejection**: lower wick ≥ 40% of the range, or close in the top 40%.
5. **RSI divergence**: lower price low, but RSI higher than at the swept swing low by `rsi_divergence_min`.
6. **Volume**: displacement candle volume ≥ `volume_multiplier` × the average.
7. **CHoCH**: a candle **closes** above the last swing high (lower high) formed before the sweep.
8. **BOS/displacement**: the break closes beyond the level by `bos_margin_atr` × ATR, and the leg has a body ≥ `displacement_atr` × ATR.
9. **Retest**: price returns into the highest zone available — FVG, broken structure (±`level_zone_atr` × ATR) or order block.
10. **Confirmation**: a 5m candle in or near the zone closes bullish above the previous 5m high (within the last `confirm_fresh_bars`).

Invalidation: any trade below the sweep low before entry, or a 15m **close** below it after entry.

Stages shown in the scanner: `SWEEP` → `DEVELOPING` (developing, **not** signals) → `SIGNAL`
or `REJECTED` (complete, but a filter failed: the reason is shown).

### Scoring (0–100)
| Component | Points |
|---|---|
| Liquidity sweep (15 with rejection, 10 without) | 15 |
| RSI divergence | 10 |
| Volume (10 at full multiplier, 5 at half) | 10 |
| Higher-timeframe alignment (1H trend 10 + 4H above/below EMA 5) | 15 |
| CHoCH | 15 |
| BOS + displacement (15 both, 8 one) | 15 |
| Retest confirmed in FVG/order block (10) or structure (7) | 10 |
| EMA trend on setup TF | 5 |
| ATR within the volatility band | 5 |

85+ = A+, 75–84 = A, 60–74 = watchlist, below 60 = no trade. Countertrend setups lose the HTF points and are flagged.

A **signal** requires: score ≥ min score (75), a confirmed sweep, a confirmed CHoCH, a retest confirmation,
TP1 R:R ≥ 2, a valid stop, volatility within the band, and the market filters (liquidity, spread, 24h range,
funding, listing age, fresh data). A high score never overrides a filter.

### Entry, stop, targets
- **Entry zone** = the retest zone. If price is inside it: MARKET entry. If price is above it, but within
  `max_entry_distance_atr`: LIMIT at the zone top, valid for `signal_expiry_bars`. Further away: rejected.
- **Stop** = sweep low − `sl_buffer_atr` × ATR. Rejected if wider than `max_sl_atr` × ATR or `max_sl_pct`.
- **TP1** = nearest untouched 15m swing liquidity ≥ 1R away; **TP2** = the next swing liquidity (15m/1H);
  **TP3** = 4H liquidity. If no further liquidity exists, TP2/TP3 fall back to R-multiples, and the alert
  labels them as projections.
- **Management** (live tracking, paper and backtest): 1/3 off at each TP, stop moved to break-even after TP1,
  max holding time 48h. If a bar touches both the stop and a target, the stop is assumed first.

## 3. Risk management
Defaults: balance $200, risk 0.5%/trade (max 1%), daily loss limit 2%, 3 trades/day, 2 consecutive losses,
min R:R 1:2, 5× isolated leverage (configurable up to 200×, with warnings).

Size = (balance × risk%) ÷ |entry − stop|. Leverage only changes margin. The calculator also warns when the
estimated liquidation is closer than the stop. The **daily kill switch** blocks new signals for the rest of
the UTC day when the loss limit is hit. It cannot be overridden from the dashboard.

## 4. Run locally (Windows/macOS/Linux, no Docker)

Requirements: Python 3.12+ and Node 20+.

```powershell
cd TRT_BOT
python -m venv .venv
.\.venv\Scripts\pip install -r backend\requirements.txt      # macOS/Linux: .venv/bin/pip
cd frontend; npm install; npm run build; cd ..
cd backend
..\.venv\Scripts\python -m uvicorn app.main:app --port 8000
```
Open http://localhost:8000. Data goes to `backend/data/` (SQLite DB, `secret.key`, logs).
For frontend development, run `npm run dev` in `frontend/` → http://localhost:5173 (it proxies the API to :8000).

## 5. Deploy on a cloud server (Docker)

```bash
git clone <your repo> trt && cd trt          # or copy the TRT_BOT folder to the server
cp .env.example .env && nano .env            # set POSTGRES_PASSWORD, TRT_SECRET_KEY, ADMIN_TOKEN
docker compose up -d --build
docker compose ps                            # trt should become "healthy"
```
By default the dashboard binds to `127.0.0.1:8000` on the server. Reach it with an SSH tunnel:
`ssh -L 8000:localhost:8000 user@server` → http://localhost:8000. To expose it publicly, put it behind
HTTPS (Caddy/Nginx) and **always set `ADMIN_TOKEN`**.

| Task | Command |
|---|---|
| Start | `docker compose up -d` |
| Stop | `docker compose stop` (open signals keep their state; tracking resumes on start) |
| Restart | `docker compose restart trt` |
| Update | `git pull && docker compose up -d --build` |
| Logs (live) | `docker compose logs -f trt` |
| Log files | inside the `trtdata` volume: `/data/logs/trt.log` (rotated, 5 × 5 MB) |
| Backup DB | `./scripts/backup.sh` → `backups/*.sql.gz` |
| Restore DB | `./scripts/restore.sh backups/<file>.sql.gz` |
| Health | `curl localhost:8000/api/health` |

Also back up `TRT_SECRET_KEY` (or `/data/secret.key`). Without it, stored Telegram credentials cannot be decrypted.

## 6. Telegram setup
1. In Telegram, message **@BotFather** → `/newbot` → copy the **bot token**.
2. Send any message to your new bot (or add it to a group/channel as admin).
3. Get the **chat ID**: open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and copy
   `"chat":{"id": ...}` (groups/channels are negative numbers).
4. Dashboard → **Settings → Telegram alerts** → paste both → **Save & verify**. A confirmation message
   is sent, and credentials are only stored if it succeeds. They are encrypted at rest and never returned to the browser.

Alerts: new signal (your format, with ID, expiry, invalidation, OKX link, local + UTC time), fill, TP1, TP2,
TP3, stop loss, break-even stop, invalidation, entry no longer valid, time exit, and scanner offline/back online.

## 7. Changing settings
Everything is in the dashboard **Settings** tab: watchlist (add/remove; only active OKX USDT perps),
auto-add top-N liquid perps, timeframes, RSI/EMA/ATR/volume/structure parameters, risk, daily limits,
filters, and toggles for sending signals and paper trading. Changes are validated server-side and apply at the next scan.
**Pause signals** on the Live Scanner tab stops new signals while the scanner keeps updating.

## 8. Backtesting & paper trading
- **Backtest tab**: choose instruments, days (3–180) and setup timeframes. Candles are downloaded once from
  `history-candles` and cached. The engine runs at every 5m close, using only candles closed by then.
  Fees, slippage, funding (where OKX history exists, about 3 months), break-even logic and the daily risk
  rules are all applied. Reports: trades, win rate, PF, max drawdown, net return, avg R, expectancy,
  long/short, per instrument and per timeframe, plus every trade.
- **Paper trading** records every live signal with a simulated size, fees and P&L. It is kept separate
  from everything else. The dashboard warns until **100 completed paper trades** exist.

## 9. Troubleshooting
| Symptom | Fix |
|---|---|
| "Scanner offline" | Check `docker compose logs trt`. Usually network or OKX rate limits; the client retries with backoff. You get a Telegram alert after 3 missed scan intervals. |
| Instrument shows `FILTERED` | Expand the row: it lists the filter (volume, spread, 24h range, funding, listing age). Adjust under Settings → Scanner filters if you understand the risk. |
| `DATA_ERROR` | OKX returned stale or inconsistent candles. That instrument is skipped and retried next scan. |
| Telegram "chat not found" | Send a message to the bot first, or use the negative ID for groups. |
| Dashboard asks for a token | `ADMIN_TOKEN` is set; enter it. |
| Clock warning in logs | Server clock is >2s off OKX; enable NTP (`timedatectl set-ntp true`). |
| Backtest slow | The first run downloads history (5m candles: ~90 requests per 30 days per coin). Later runs use the cache. |

## 10. Tests
```powershell
cd backend
..\.venv\Scripts\python -m pytest -q
```
Includes a **look-ahead test**: engine output at time *t* on full history must equal its output on history cut at *t*.

## 11. Free 24/7 alerts with GitHub Actions (no server, PC can be off)

`.github/workflows/scan.yml` runs `python -m app.runner` every 5 minutes on GitHub's servers:
one scan + one follow-up pass (fills, TP1/2/3, stop, invalidation), Telegram alerts, then exit.
Bot memory (`backend/data/trt.db`: signals, duplicates, open trades, paper trades) is kept between
runs with the Actions cache. `keepalive.yml` commits a heartbeat weekly, because GitHub pauses schedules after 60 idle days.

Setup:
1. Push this folder to a **public** GitHub repository (public = unlimited free Actions minutes).
2. Repo → **Settings → Secrets and variables → Actions → New repository secret**:
   `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, and optionally `TRT_SECRET_KEY`.
3. Repo → **Actions** tab → enable workflows → **TRT BOT scanner → Run workflow** once to test.
4. Change settings by editing `trt_settings.json` on GitHub (watchlist, risk, timeframes…). The next run uses them.

Limits: no dashboard; GitHub may start scheduled runs 5–15 min late or skip some at busy times;
the "scanner offline" alert cannot fire when GitHub isn't running. Logs: Actions tab → any run → "Scan OKX…" step.
