"""Historical backtest on real OKX candles.

No look-ahead:
  * The engine is evaluated at each entry-TF bar close t with only candles whose close time <= t.
  * Swing pivots are only used after their right-side bars have closed.
  * Trades are simulated on later bars only; same-bar stop+target assumes the stop.
  * Account risk rules use only trades closed before each new entry.
Costs: taker fee on entry and every exit, slippage on market fills and stops, funding where OKX history exists.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

from sqlalchemy import select

from .analytics import report
from .db import session_scope
from .models import BacktestRun, CandleCache, utcnow
from .okx import Candle, OKXClient
from .settings_store import BAR_MS, BotSettings
from .strategy.engine import Frames, evaluate
from .strategy.series import Series
from .strategy.trade import TradeState

log = logging.getLogger("trt.backtest")
WARMUP_BARS = 300


def _load_cache(inst: str, bar: str, start: int, end: int) -> list[Candle]:
    with session_scope() as s:
        rows = s.scalars(select(CandleCache).where(CandleCache.inst_id == inst, CandleCache.bar == bar,
                                                   CandleCache.ts >= start, CandleCache.ts <= end)
                         .order_by(CandleCache.ts)).all()
        return [Candle(r.ts, r.o, r.h, r.l, r.c, r.v) for r in rows]


def _save_cache(inst: str, bar: str, candles: list[Candle]) -> None:
    if not candles:
        return
    with session_scope() as s:
        existing = set(s.scalars(select(CandleCache.ts).where(
            CandleCache.inst_id == inst, CandleCache.bar == bar,
            CandleCache.ts >= candles[0].ts, CandleCache.ts <= candles[-1].ts)).all())
        s.add_all([CandleCache(inst_id=inst, bar=bar, ts=c.ts, o=c.o, h=c.h, l=c.l, c=c.c, v=c.v)
                   for c in candles if c.ts not in existing])


async def load_history(okx: OKXClient, inst: str, bar: str, start: int, end: int, progress=None) -> list[Candle]:
    """Candles [start, end] from the DB cache, fetching only missing ranges from OKX."""
    step = BAR_MS[bar]
    cached = _load_cache(inst, bar, start, end)
    if cached and cached[0].ts <= start + step and cached[-1].ts >= end - 2 * step \
            and len(cached) >= (end - start) // step * 0.98:
        return cached
    fetched = await okx.history_candles(inst, bar, start, end + step, progress=progress)
    _save_cache(inst, bar, fetched)
    return _load_cache(inst, bar, start, end)


def _series(bar: str, candles: list[Candle], cfg: BotSettings) -> Series:
    st = cfg.strategy
    return Series.build(bar, BAR_MS[bar], candles, ema_fast=st.ema_fast, ema_slow=st.ema_slow, rsi_n=st.rsi_period,
                        atr_n=st.atr_period, vol_n=st.volume_sma, swing_len=st.swing_length)


def simulate_instrument(inst: str, fr: Frames, start_ms: int, end_ms: int, cfg: BotSettings,
                        funding: list[tuple[int, float]], cancel=lambda: False) -> tuple[list[dict], dict]:
    """Walk entry-TF bars, evaluate the engine, simulate each signal. Returns (trades, stats)."""
    E, S = fr.entry, fr.setup
    rk, st = cfg.risk, cfg.strategy
    trades: list[dict] = []
    used_keys: set[str] = set()
    stats = {"evaluations": 0, "signals": 0, "unfilled": 0}
    i0 = next((i for i in range(len(E)) if E.close_time(i) >= start_ms), len(E))
    fidx = 0
    open_t: dict | None = None
    for i in range(i0, len(E)):
        if cancel():
            raise asyncio.CancelledError()
        t = E.close_time(i)
        if t > end_ms:
            break
        if open_t is not None:
            ts: TradeState = open_t["ts"]
            # funding payments that fell inside this bar
            while fidx < len(funding) and funding[fidx][0] <= t:
                ft, rate = funding[fidx]
                if ft > open_t["fill_time"] and ts.status == "OPEN":
                    ts.apply_funding(rate, E.c[i])
                fidx += 1
            was_pending = ts.status == "PENDING"
            ts.on_bar(E.h[i], E.l[i])
            if was_pending and ts.status == "OPEN":
                open_t["fill_time"] = t
            # invalidation on setup-TF close beyond the sweep extreme
            if ts.status == "OPEN":
                si = S.index_at(t)
                if si >= 0 and S.close_time(si) == t and open_t["sign"] * (S.c[si] - open_t["inv"]) < 0:
                    ts.close_at(S.c[si], "INVALIDATED")
            if ts.status == "PENDING" and t >= open_t["expires"]:
                ts.close_at(E.c[i], "TIME_EXIT")
            if ts.status == "OPEN" and t - open_t["fill_time"] >= st.max_hold_hours * 3_600_000:
                ts.close_at(E.c[i], "TIME_EXIT")
            if ts.status == "CLOSED":
                if ts.fill is not None:
                    trades.append({
                        "inst_id": inst, "direction": open_t["direction"], "setup_tf": S.bar,
                        "signal_time": open_t["signal_time"], "entry_time": open_t["fill_time"], "exit_time": t,
                        "closed_at": datetime.fromtimestamp(t / 1000, timezone.utc).isoformat(),
                        "r": round(ts.net_r, 4), "gross_r": round(ts.gross_r, 4), "fee_r": round(ts.fee_r, 4),
                        "funding_r": round(ts.funding_r, 4), "outcome": ts.outcome, "exit_reason": ts.exit_reason,
                        "score": open_t["score"], "grade": open_t["grade"], "entry": ts.fill, "stop": ts.stop,
                        "tps": ts.tps, "planned_rr": open_t["rr"],
                    })
                else:
                    stats["unfilled"] += 1
                open_t = None
            continue
        while fidx < len(funding) and funding[fidx][0] <= t:
            fidx += 1
        stats["evaluations"] += 1
        res = evaluate(inst, fr, t, cfg, live_price=None)
        if res.stage != "SIGNAL" or res.setup_key in used_keys:
            continue
        used_keys.add(res.setup_key)
        stats["signals"] += 1
        ts = TradeState(res.direction, res.entry, res.stop_loss, list(res.tps), rk.taker_fee_pct / 100,
                        rk.slippage_pct / 100, st.move_sl_to_be_after_tp1)
        if res.entry_mode == "MARKET":
            ts.open(E.c[i], market=True)
        open_t = {"ts": ts, "direction": res.direction, "sign": 1 if res.direction == "LONG" else -1,
                  "inv": res.sweep_extreme, "signal_time": t, "fill_time": t,
                  "expires": t + st.signal_expiry_bars * BAR_MS[S.bar], "score": res.score, "grade": res.grade,
                  "rr": res.rrs}
    return trades, stats


def apply_account_rules(trades: list[dict], cfg: BotSettings, start_balance: float) -> tuple[list[dict], int]:
    """Chronological portfolio pass: position sizing + daily limits, using only already-closed trades."""
    rk = cfg.risk
    accepted: list[dict] = []
    skipped = 0
    balance = start_balance
    pending_close: list[dict] = []  # accepted trades not yet closed
    closed_by_day: dict[str, list[dict]] = {}
    taken_by_day: dict[str, int] = {}
    for t in sorted(trades, key=lambda x: x["entry_time"]):
        # settle trades that closed before this entry
        for p in sorted([p for p in pending_close if p["exit_time"] <= t["entry_time"]], key=lambda x: x["exit_time"]):
            balance += p["pnl"]
            pending_close.remove(p)
            closed_by_day.setdefault(p["day_closed"], []).append(p)
        day = datetime.fromtimestamp(t["entry_time"] / 1000, timezone.utc).strftime("%Y-%m-%d")
        today = closed_by_day.get(day, [])
        loss_pct = -sum(x["r"] * x["risk_pct"] for x in today)
        consec = 0
        for x in reversed(today):
            if x["r"] < -0.05:
                consec += 1
            else:
                break
        if (loss_pct >= rk.daily_max_loss_pct or taken_by_day.get(day, 0) >= rk.max_trades_per_day
                or consec >= rk.max_consecutive_losses or balance <= 0):
            skipped += 1
            continue
        # one open position per instrument already guaranteed by the simulator
        risk_usd = balance * rk.risk_pct / 100
        t = dict(t, risk_pct=rk.risk_pct, risk_usd=round(risk_usd, 4), pnl=round(t["r"] * risk_usd, 4),
                 balance_before=round(balance, 4),
                 day_closed=datetime.fromtimestamp(t["exit_time"] / 1000, timezone.utc).strftime("%Y-%m-%d"))
        taken_by_day[day] = taken_by_day.get(day, 0) + 1
        accepted.append(t)
        pending_close.append(t)
    return accepted, skipped


async def run_backtest(run_id: int, params: dict, cfg: BotSettings, okx: OKXClient) -> None:
    def progress(msg: str):
        with session_scope() as s:
            r = s.get(BacktestRun, run_id)
            r.progress = msg[:200]

    try:
        insts: list[str] = params["instruments"]
        days: int = params["days"]
        setup_tfs: list[str] = params.get("setup_timeframes") or [cfg.timeframes.setup]
        start_balance: float = params.get("start_balance") or cfg.risk.account_balance
        end_ms = (okx.now_ms() // BAR_MS["5m"]) * BAR_MS["5m"]
        start_ms = end_ms - days * 86_400_000
        all_trades: list[dict] = []
        coverage: dict = {}
        stats_all: dict = {}
        t0 = time.time()
        for setup_tf in setup_tfs:
            tcfg = cfg.model_copy(deep=True)
            tcfg.timeframes.setup = setup_tf
            if BAR_MS[tcfg.timeframes.entry] > BAR_MS[setup_tf]:
                tcfg.timeframes.entry = setup_tf
            tf = tcfg.timeframes
            for inst in insts:
                bars = {"setup": tf.setup, "trend": tf.trend, "major": tf.major, "entry": tf.entry}
                data: dict[str, list[Candle]] = {}
                for role, bar in bars.items():
                    warm = (WARMUP_BARS if role != "entry" else 60) * BAR_MS[bar]
                    progress(f"{setup_tf} {inst}: downloading {bar} candles")
                    data[role] = await load_history(okx, inst, bar, start_ms - warm, end_ms,
                                                    progress=lambda n, b=bar, i=inst: progress(f"{setup_tf} {i}: {b} {n} candles"))
                    if len(data[role]) < 100:
                        raise RuntimeError(f"not enough {bar} history for {inst}")
                coverage[f"{inst} {setup_tf}"] = {
                    r: {"bar": bars[r], "candles": len(c),
                        "from": datetime.fromtimestamp(c[0].ts / 1000, timezone.utc).isoformat(),
                        "to": datetime.fromtimestamp(c[-1].ts / 1000, timezone.utc).isoformat()}
                    for r, c in data.items()}
                funding: list[tuple[int, float]] = []
                if params.get("include_funding", True):
                    try:
                        after = None
                        while True:
                            rows = await okx.funding_rate_history(inst, after=after)
                            if not rows:
                                break
                            funding += [(int(r["fundingTime"]), float(r.get("realizedRate") or r["fundingRate"])) for r in rows]
                            oldest = min(int(r["fundingTime"]) for r in rows)
                            if oldest <= start_ms or len(rows) < 100:
                                break
                            after = oldest
                    except Exception as e:  # funding history is limited on OKX (~3 months)
                        log.warning("funding history %s: %s", inst, e)
                    funding = sorted(set(f for f in funding if start_ms <= f[0] <= end_ms))
                fr = Frames(*(_series(bars[r], data[r], tcfg) for r in ("setup", "trend", "major", "entry")))
                progress(f"{setup_tf} {inst}: simulating")
                trades, st = await asyncio.to_thread(simulate_instrument, inst, fr, start_ms, end_ms, tcfg, funding)
                st["funding_points"] = len(funding)
                stats_all[f"{inst} {setup_tf}"] = st
                all_trades += trades
        accepted, skipped = apply_account_rules(all_trades, cfg, start_balance)
        rep = report(accepted, start_balance)
        rep["summary"]["start_balance"] = start_balance
        rep["long"] = rep["by_direction"].get("LONG")
        rep["short"] = rep["by_direction"].get("SHORT")
        result = {
            **rep,
            "trades_list": accepted,
            "candidate_trades": len(all_trades),
            "skipped_by_risk_rules": skipped,
            "engine_stats": stats_all,
            "data_coverage": coverage,
            "period": {"from": datetime.fromtimestamp(start_ms / 1000, timezone.utc).isoformat(),
                       "to": datetime.fromtimestamp(end_ms / 1000, timezone.utc).isoformat(), "days": days},
            "assumptions": [
                f"Fills/exits simulated on {cfg.timeframes.entry} bars; a bar touching stop and target counts as a stop.",
                "Exits: 1/3 at TP1, TP2, TP3; stop to break-even after TP1" if cfg.strategy.move_sl_to_be_after_tp1
                else "Exits: 1/3 at TP1, TP2, TP3; stop not moved",
                f"Taker fee {cfg.risk.taker_fee_pct}% per side, slippage {cfg.risk.slippage_pct}% on market fills and stops.",
                "Funding applied where OKX funding history is available (OKX keeps about 3 months).",
                f"Risk {cfg.risk.risk_pct}% of current balance per trade, daily limits as configured.",
            ],
            "runtime_sec": round(time.time() - t0, 1),
        }
        with session_scope() as s:
            r = s.get(BacktestRun, run_id)
            r.status, r.result, r.finished_at, r.progress = "DONE", result, utcnow(), "done"
    except asyncio.CancelledError:
        with session_scope() as s:
            r = s.get(BacktestRun, run_id)
            r.status, r.error, r.finished_at = "FAILED", "cancelled", utcnow()
        raise
    except Exception as e:
        log.exception("backtest %s failed", run_id)
        with session_scope() as s:
            r = s.get(BacktestRun, run_id)
            r.status, r.error, r.finished_at = "FAILED", f"{type(e).__name__}: {e}", utcnow()
