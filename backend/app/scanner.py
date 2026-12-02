"""Live market scanner: OKX data -> filters -> reversal engine -> signals.

Runs three background loops: scan, tracker (signal follow-ups / paper trades) and watchdog.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .config import get_env
from .db import session_scope
from .models import AppState, PaperTrade, ScannerSnapshot, Signal, SignalEvent, utcnow
from .okx import Candle, DataValidationError, OKXClient, OKXError
from .risk import daily_state, position_size
from .settings_store import BAR_MS, BotSettings, get_settings
from .strategy.engine import Frames, SetupResult, evaluate
from .strategy.series import Series
from .strategy.trade import TradeState
from .telegram import TelegramService, format_event, format_signal
from .ws import hub

log = logging.getLogger("trt.scanner")


def build_series(bar: str, candles: list[Candle], cfg: BotSettings) -> Series:
    st = cfg.strategy
    return Series.build(bar, BAR_MS[bar], candles, ema_fast=st.ema_fast, ema_slow=st.ema_slow, rsi_n=st.rsi_period,
                        atr_n=st.atr_period, vol_n=st.volume_sma, swing_len=st.swing_length)


def trend_label(s: Series) -> str:
    i = len(s) - 1
    if i < 1 or s.ema_fast[i] is None or s.ema_slow[i] is None:
        return "UNKNOWN"
    if s.c[i] > s.ema_fast[i] > s.ema_slow[i]:
        return "BULLISH"
    if s.c[i] < s.ema_fast[i] < s.ema_slow[i]:
        return "BEARISH"
    return "RANGING"


def _state_get(key: str, default: dict) -> dict:
    with session_scope() as s:
        row = s.get(AppState, key)
        return dict(row.value) if row else dict(default)


def _state_set(key: str, value: dict) -> None:
    with session_scope() as s:
        row = s.get(AppState, key)
        if row:
            row.value = value
        else:
            s.add(AppState(key=key, value=value))


class ScannerService:
    def __init__(self):
        self.okx = OKXClient(get_env().okx_base_url)
        self.telegram = TelegramService()
        self.instruments: dict[str, dict] = {}
        self.instruments_at = 0.0
        self.tickers: dict[str, dict] = {}
        self.open_interest: dict[str, dict] = {}
        self.funding: dict[str, tuple[float, dict]] = {}
        self.candles: dict[tuple[str, str], list[Candle]] = {}
        self.tasks: list[asyncio.Task] = []
        self.scan_now = asyncio.Event()
        st = _state_get("scanner", {"paused": False})
        self.paused: bool = bool(st.get("paused", False))
        self.last_success: float | None = st.get("last_success")
        self.last_error: str | None = None
        self.last_scan_duration: float | None = None
        self.scan_count = 0
        self.offline_alerted = False
        self.started_at = time.time()
        self.universe: list[str] = []

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        try:
            await self.okx.sync_time()
        except OKXError as e:
            log.warning("time sync failed at start: %s", e)
        self.tasks = [asyncio.create_task(self._loop(self.scan_once, "scan", lambda c: c.scanner.scan_interval_sec, True)),
                      asyncio.create_task(self._loop(self.track_once, "tracker", lambda c: c.scanner.tracker_interval_sec)),
                      asyncio.create_task(self._watchdog()),
                      asyncio.create_task(self._time_sync())]
        await self.telegram.send("⚡ TRT BOT started — scanner online. Signals only, no live orders.")

    async def stop(self) -> None:
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self._persist_state()
        await self.okx.close()
        await self.telegram.close()

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        self._persist_state()

    def _persist_state(self) -> None:
        _state_set("scanner", {"paused": self.paused, "last_success": self.last_success, "last_error": self.last_error})

    async def _loop(self, fn, name: str, interval_of, wakeable: bool = False) -> None:
        while True:
            t0 = time.time()
            try:
                await fn()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # keep running whatever happens
                log.exception("%s loop error: %s", name, e)
                if name == "scan":
                    self.last_error = f"{type(e).__name__}: {e}"
            wait = max(1.0, interval_of(get_settings()) - (time.time() - t0))
            if wakeable:
                try:
                    await asyncio.wait_for(self.scan_now.wait(), timeout=wait)
                except asyncio.TimeoutError:
                    pass
                self.scan_now.clear()
            else:
                await asyncio.sleep(wait)

    async def _time_sync(self) -> None:
        while True:
            await asyncio.sleep(600)
            try:
                off = await self.okx.sync_time()
                if abs(off) > 2000:
                    log.warning("local clock differs from OKX server by %d ms", off)
            except OKXError as e:
                log.warning("time sync failed: %s", e)

    async def _watchdog(self) -> None:
        while True:
            await asyncio.sleep(30)
            cfg = get_settings()
            limit = max(3 * cfg.scanner.scan_interval_sec, 180)
            age = time.time() - self.last_success if self.last_success else time.time() - self.started_at
            if age > limit and not self.offline_alerted:
                self.offline_alerted = True
                await self.telegram.send(
                    f"⚠️ TRT BOT scanner OFFLINE / degraded\nNo successful market update for {int(age)}s.\n"
                    f"Last error: {self.last_error or 'unknown'}\nNo new signals until data is restored.")
                await hub.broadcast("status", self.status())
            elif age <= limit and self.offline_alerted:
                self.offline_alerted = False
                await self.telegram.send("✅ TRT BOT scanner back online.")
                await hub.broadcast("status", self.status())

    def status(self) -> dict:
        cfg = get_settings()
        age = (time.time() - self.last_success) if self.last_success else None
        return {
            "online": age is not None and age <= max(3 * cfg.scanner.scan_interval_sec, 180),
            "paused": self.paused,
            "signals_enabled": cfg.scanner.signals_enabled,
            "last_success": datetime.fromtimestamp(self.last_success, timezone.utc).isoformat() if self.last_success else None,
            "last_update_age_sec": round(age, 1) if age is not None else None,
            "last_error": self.last_error,
            "last_scan_duration_sec": self.last_scan_duration,
            "scan_count": self.scan_count,
            "time_offset_ms": self.okx.time_offset_ms,
            "universe": self.universe,
            "telegram_configured": self.telegram.configured(),
            "telegram_last_error": self.telegram.last_error,
            "uptime_sec": round(time.time() - self.started_at),
        }

    # ------------------------------------------------------------------ market data
    async def refresh_instruments(self, force: bool = False) -> dict[str, dict]:
        if force or not self.instruments or time.time() - self.instruments_at > 3600:
            data = await self.okx.instruments()
            self.instruments = {d["instId"]: d for d in data
                                if d.get("settleCcy") == "USDT" and d.get("ctType") == "linear"
                                and d["instId"].endswith("-USDT-SWAP")}
            self.instruments_at = time.time()
        return self.instruments

    async def _funding(self, inst: str) -> dict | None:
        cached = self.funding.get(inst)
        if cached and time.time() - cached[0] < 300:
            return cached[1]
        try:
            d = await self.okx.funding_rate(inst)
        except OKXError as e:
            log.warning("funding rate %s: %s", inst, e)
            return cached[1] if cached else None
        self.funding[inst] = (time.time(), d or {})
        return d

    async def get_candles(self, inst: str, bar: str) -> list[Candle]:
        key = (inst, bar)
        cached = self.candles.get(key)
        now = self.okx.now_ms()
        if cached and now < cached[-1].ts + 2 * BAR_MS[bar]:
            return cached  # no newer candle can have closed yet
        data = await self.okx.candles(inst, bar, 300)
        self.candles[key] = data
        return data

    def market_filters(self, inst: str, cfg: BotSettings) -> tuple[list[str], dict]:
        sc = cfg.scanner
        meta = self.instruments.get(inst)
        t = self.tickers.get(inst)
        reasons: list[str] = []
        info: dict = {}
        if meta is None:
            return ["not an active OKX USDT perpetual"], info
        if meta.get("state") != "live":
            reasons.append(f"contract state {meta.get('state')}")
        try:
            age_days = (self.okx.now_ms() - int(meta.get("listTime") or 0)) / 86_400_000
        except ValueError:
            age_days = 0
        if age_days < sc.min_listing_days:
            reasons.append(f"listed {age_days:.0f}d ago (< {sc.min_listing_days}d)")
        if t is None:
            reasons.append("no ticker data")
            return reasons, info
        try:
            last, bid, ask = float(t["last"]), float(t["bidPx"] or 0), float(t["askPx"] or 0)
            vol_usd = float(t["volCcy24h"]) * last
            hi, lo, op = float(t["high24h"]), float(t["low24h"]), float(t["open24h"])
            ts = int(t["ts"])
        except (KeyError, ValueError, TypeError):
            return reasons + ["unreliable ticker data"], info
        info.update(price=last, bid=bid, ask=ask, volume_usd_24h=vol_usd,
                    change_24h_pct=(last / op - 1) * 100 if op else None, ticker_ts=ts)
        if self.okx.now_ms() - ts > 60_000:
            reasons.append("stale ticker")
        if bid <= 0 or ask <= 0 or ask < bid:
            reasons.append("invalid order book")
        else:
            spread = (ask - bid) / ((ask + bid) / 2) * 100
            info["spread_pct"] = spread
            if spread > sc.max_spread_pct:
                reasons.append(f"spread {spread:.3f}% > {sc.max_spread_pct}%")
        if vol_usd < sc.min_volume_usd_24h:
            reasons.append(f"24h volume ${vol_usd / 1e6:.1f}M < ${sc.min_volume_usd_24h / 1e6:.0f}M")
        rng = (hi / lo - 1) * 100 if lo > 0 else 0
        info["range_24h_pct"] = rng
        if rng > sc.max_24h_range_pct:
            reasons.append(f"24h range {rng:.1f}% > {sc.max_24h_range_pct}% (abnormal volatility)")
        meta_ct = {"ct_val": float(meta.get("ctVal") or 0), "lot_sz": float(meta.get("lotSz") or 0),
                   "min_sz": float(meta.get("minSz") or 0), "tick_sz": float(meta.get("tickSz") or 0)}
        info["contract"] = meta_ct
        oi = self.open_interest.get(inst)
        if oi:
            try:
                info["open_interest_usd"] = float(oi.get("oiUsd") or 0)
            except ValueError:
                pass
        return reasons, info

    def build_universe(self, cfg: BotSettings) -> list[str]:
        uni = [i for i in cfg.scanner.watchlist]
        n = cfg.scanner.auto_select_top
        if n > 0:
            ranked = []
            for inst, t in self.tickers.items():
                if inst not in self.instruments or self.instruments[inst].get("state") != "live":
                    continue
                try:
                    ranked.append((float(t["volCcy24h"]) * float(t["last"]), inst))
                except (KeyError, ValueError, TypeError):
                    continue
            for _, inst in sorted(ranked, reverse=True)[:n]:
                if inst not in uni:
                    uni.append(inst)
        return uni

    # ------------------------------------------------------------------ scan
    async def scan_once(self) -> None:
        t0 = time.time()
        cfg = get_settings()
        await self.refresh_instruments()
        self.tickers = {t["instId"]: t for t in await self.okx.tickers()}
        try:
            self.open_interest = {d["instId"]: d for d in await self.okx.open_interest()}
        except OKXError as e:
            log.warning("open interest unavailable: %s", e)
        self.universe = self.build_universe(cfg)
        results = await asyncio.gather(*(self._scan_inst(inst, cfg) for inst in self.universe), return_exceptions=True)
        snaps = []
        errors = 0
        for inst, res in zip(self.universe, results):
            if isinstance(res, Exception):
                errors += 1
                log.warning("scan %s failed: %s", inst, res)
                res = {"inst_id": inst, "status": "DATA_ERROR", "notes": [str(res)[:200]], "updated_at": utcnow().isoformat()}
            snaps.append(res)
        with session_scope() as s:
            for snap in snaps:
                row = s.get(ScannerSnapshot, snap["inst_id"])
                if row:
                    row.data = snap
                else:
                    s.add(ScannerSnapshot(inst_id=snap["inst_id"], data=snap))
            stale = s.scalars(select(ScannerSnapshot).where(ScannerSnapshot.inst_id.not_in(self.universe))).all()
            for row in stale:
                s.delete(row)
        if errors and errors == len(self.universe):
            self.last_error = "all instruments failed - see logs"
        else:
            self.last_success = time.time()
            self.last_error = None if not errors else f"{errors} instrument(s) failed"
        self.scan_count += 1
        self.last_scan_duration = round(time.time() - t0, 2)
        self._persist_state()
        await hub.broadcast("scanner", snaps)
        await hub.broadcast("status", self.status())

    async def _scan_inst(self, inst: str, cfg: BotSettings) -> dict:
        tf = cfg.timeframes
        reasons, info = self.market_filters(inst, cfg)
        snap = {"inst_id": inst, "updated_at": utcnow().isoformat(), **info, "filter_reasons": reasons}
        fr = await self._funding(inst) if inst in self.instruments else None
        if fr:
            try:
                rate = float(fr.get("fundingRate") or 0) * 100
                snap["funding_rate_pct"] = rate
                if abs(rate) > cfg.scanner.max_abs_funding_pct:
                    reasons.append(f"extreme funding {rate:.3f}%")
            except ValueError:
                pass
        if reasons:
            snap.update(status="FILTERED", stage="NONE", score=0)
            return snap
        bars = [tf.setup, tf.trend, tf.major, tf.entry]
        try:
            cs = await asyncio.gather(*(self.get_candles(inst, b) for b in bars))
        except DataValidationError as e:
            snap.update(status="DATA_ERROR", stage="NONE", score=0, notes=[str(e)])
            return snap
        if any(len(c) < 100 for c in cs[:2]):
            snap.update(status="FILTERED", stage="NONE", score=0, filter_reasons=["insufficient candle history"])
            return snap
        S, T, M, E = (build_series(b, c, cfg) for b, c in zip(bars, cs))
        frames = Frames(S, T, M, E)
        now = self.okx.now_ms()
        price = info["price"]
        res = evaluate(inst, frames, now, cfg, live_price=price)
        snap.update(
            status=res.stage, stage=res.stage, direction=res.direction if res.stage != "NONE" else None,
            score=res.score, grade=res.grade, trend=trend_label(T), major_trend=trend_label(M),
            notes=res.notes, reject_reason=res.reject_reason, setup=res.to_dict() if res.stage != "NONE" else None,
            last_candle_close=datetime.fromtimestamp(S.close_time(len(S) - 1) / 1000, timezone.utc).isoformat(),
        )
        if res.stage == "SIGNAL":
            issued = await self._maybe_issue(res, cfg, info)
            snap["signal_issue"] = issued
        return snap

    async def _maybe_issue(self, res: SetupResult, cfg: BotSettings, info: dict) -> str:
        if self.paused or not cfg.scanner.signals_enabled:
            return "not issued: signals paused"
        ds = daily_state(cfg.risk)
        if ds["blocked"]:
            return "not issued: " + "; ".join(ds["block_reasons"])
        with session_scope() as s:
            if s.scalar(select(Signal.id).where(Signal.setup_key == res.setup_key)):
                return "already issued (duplicate setup)"
            if s.scalar(select(Signal.id).where(Signal.inst_id == res.inst_id, Signal.status != "CLOSED")):
                return "not issued: an open signal already exists for this instrument"
        now = utcnow()
        sid = f"TRT-{now:%y%m%d}-{uuid.uuid4().hex[:6].upper()}"
        rk = cfg.risk
        sign = 1 if res.direction == "LONG" else -1
        ts = TradeState(res.direction, res.entry, res.stop_loss, list(res.tps), rk.taker_fee_pct / 100,
                        rk.slippage_pct / 100, cfg.strategy.move_sl_to_be_after_tp1)
        events: list[tuple[str, float]] = []
        if res.entry_mode == "MARKET":
            fill_ref = info.get("ask") if sign > 0 else info.get("bid")
            events = ts.open(fill_ref or info["price"], market=True)
        inv = f"{res.setup_tf} candle close {'below' if sign > 0 else 'above'} {res.sweep_extreme:g} (sweep {'low' if sign > 0 else 'high'})"
        sig = Signal(
            id=sid, setup_key=res.setup_key, inst_id=res.inst_id, direction=res.direction, setup_tf=res.setup_tf,
            trend_tf=res.trend_tf, grade=res.grade, score=res.score, components=res.components,
            entry_low=res.zone_low, entry_high=res.zone_high, entry_price=res.entry, stop_loss=res.stop_loss,
            tp1=res.tps[0], tp2=res.tps[1], tp3=res.tps[2], rr1=res.rrs[0], rr2=res.rrs[1], rr3=res.rrs[2],
            invalidation_level=res.sweep_extreme, invalidation_text=inv, risk_pct=rk.risk_pct,
            status="ACTIVE" if ts.status == "OPEN" else "PENDING", current_sl=res.stop_loss,
            fill_price=ts.fill, filled_at=now if ts.status == "OPEN" else None, trade_state=ts.to_dict(),
            details={"checks": res.checks, "notes": res.notes, "zone_type": res.zone_type, "entry_mode": res.entry_mode,
                     "tp_sources": res.tp_sources, "countertrend": res.countertrend, "htf": res.htf,
                     "atr": res.atr, "atr_pct": res.atr_pct, "sweep_time": res.sweep_time, "choch_time": res.choch_time,
                     "swept_level": res.swept_level, "choch_level": res.choch_level, "market": info},
            last_price=info["price"], last_checked_ts=(self.okx.now_ms() // 60_000) * 60_000,
            created_at=now, expires_at=now + timedelta(milliseconds=cfg.strategy.signal_expiry_bars * BAR_MS[res.setup_tf]),
        )
        with session_scope() as s:
            s.add(sig)
            s.flush()
            s.add(SignalEvent(signal_id=sid, type="ISSUED", price=info["price"], message=f"score {res.score}"))
            for et, px in events:
                s.add(SignalEvent(signal_id=sid, type=et, price=px))
            if cfg.scanner.paper_trading:
                s.add(self._paper_trade(sig, ts, cfg, info))
        log.info("SIGNAL %s %s %s score=%d", sid, res.inst_id, res.direction, res.score)
        await self.telegram.send(format_signal(sig))
        await hub.broadcast("signal", {"id": sid, "inst_id": sig.inst_id, "direction": sig.direction, "score": sig.score})
        return f"issued {sid}"

    def _paper_trade(self, sig: Signal, ts: TradeState, cfg: BotSettings, info: dict) -> PaperTrade:
        rk = cfg.risk
        c = info.get("contract", {})
        entry = ts.fill or sig.entry_price
        ps = position_size(balance=rk.account_balance, risk_pct=rk.risk_pct, entry=entry, stop=sig.stop_loss,
                           leverage=rk.leverage, taker_fee_pct=rk.taker_fee_pct, max_risk_pct=rk.max_risk_pct)
        qty = ps["position_size"]
        ct_val = c.get("ct_val") or 0
        return PaperTrade(
            signal_id=sig.id, inst_id=sig.inst_id, direction=sig.direction, setup_tf=sig.setup_tf,
            balance_at_open=rk.account_balance, risk_usd=ps["dollar_risk"], qty=qty,
            contracts=(qty / ct_val) if ct_val else 0, leverage=rk.leverage, entry=ts.fill,
            stop_loss=sig.stop_loss, tp1=sig.tp1, tp2=sig.tp2, tp3=sig.tp3, notional=ps["notional_value"],
            margin=ps["required_margin"], status="OPEN" if ts.status == "OPEN" else "PENDING",
            opened_at=sig.filled_at,
        )

    # ------------------------------------------------------------------ tracker
    async def track_once(self) -> None:
        with session_scope() as s:
            open_ids = s.scalars(select(Signal.id).where(Signal.status != "CLOSED")).all()
        if not open_ids:
            return
        try:
            self.tickers = {x["instId"]: x for x in await self.okx.tickers()}
        except OKXError as e:
            log.warning("tracker ticker refresh failed: %s", e)
        for sid in open_ids:
            try:
                await self._track(sid)
            except (OKXError, DataValidationError) as e:
                log.warning("tracking %s: %s", sid, e)

    async def _track(self, sid: str) -> None:
        cfg = get_settings()
        with session_scope() as s:
            sig = s.get(Signal, sid)
            if sig is None or sig.status == "CLOSED":
                return
            inst, last_checked = sig.inst_id, sig.last_checked_ts or 0
            ts = TradeState.from_dict(sig.trade_state)
            created_ms = int(sig.created_at.timestamp() * 1000)
            expires, filled_at = sig.expires_at, sig.filled_at
            setup_tf, inv_level, sign = sig.setup_tf, sig.invalidation_level, 1 if sig.direction == "LONG" else -1
        events: list[tuple[str, float]] = []
        # 1) confirmed 1m candles since the last check (complete price path, no gaps)
        ones = await self.okx.candles(inst, "1m", 100)
        for c in ones:
            if c.ts <= last_checked or ts.status == "CLOSED":
                continue
            events += ts.on_bar(c.h, c.l)
            last_checked = c.ts
        # 2) live price for the still-forming minute
        price = None
        try:
            tk = self.tickers[inst]
            if self.okx.now_ms() - int(tk["ts"]) < 60_000:  # never act on a stale price
                price = float(tk["last"])
        except (KeyError, ValueError, TypeError):
            pass
        if price and ts.status != "CLOSED":
            events += ts.on_bar(price, price)
        # 3) invalidation: setup-TF close beyond the sweep extreme
        if ts.status == "OPEN":
            for c in await self.get_candles(inst, setup_tf):
                if c.ts + BAR_MS[setup_tf] > created_ms and sign * (c.c - inv_level) < 0:
                    events += ts.close_at(c.c, "INVALIDATED")
                    break
        # 4) expiry / max hold
        now = utcnow()
        if ts.status == "PENDING" and now > expires.replace(tzinfo=expires.tzinfo or timezone.utc):
            events += ts.close_at(price or ts.entry, "TIME_EXIT")
        if ts.status == "OPEN" and filled_at is not None:
            fa = filled_at.replace(tzinfo=filled_at.tzinfo or timezone.utc)
            if now - fa > timedelta(hours=cfg.strategy.max_hold_hours) and price:
                events += ts.close_at(price, "TIME_EXIT")
        # 5) funding on open trades
        if ts.status == "OPEN":
            await self._apply_funding(sid, inst, ts)
        await self._persist_track(sid, ts, events, price, last_checked)

    async def _apply_funding(self, sid: str, inst: str, ts: TradeState) -> None:
        with session_scope() as s:
            sig = s.get(Signal, sid)
            nxt = (sig.details or {}).get("next_funding_ms")
        now = self.okx.now_ms()
        fr = await self._funding(inst)
        if not fr:
            return
        if nxt and now >= nxt:
            try:
                ts.apply_funding(float(fr.get("fundingRate") or 0), float(self.tickers[inst]["last"]))
            except (KeyError, ValueError):
                pass
            self.funding.pop(inst, None)
            fr = await self._funding(inst) or fr
        with session_scope() as s:
            sig = s.get(Signal, sid)
            d = dict(sig.details or {})
            try:
                d["next_funding_ms"] = int(fr.get("fundingTime") or 0) or None
            except ValueError:
                pass
            sig.details = d

    async def _persist_track(self, sid: str, ts: TradeState, events: list, price: float | None, last_checked: int) -> None:
        msgs = []
        with session_scope() as s:
            sig = s.get(Signal, sid)
            sig.trade_state = ts.to_dict()
            sig.last_checked_ts = last_checked
            if price:
                sig.last_price = price
            sig.current_sl = ts.current_stop if ts.current_stop is not None else sig.stop_loss
            sig.tp1_hit, sig.tp2_hit, sig.tp3_hit = ts.hits
            if ts.fill is not None and sig.fill_price is None:
                sig.fill_price, sig.filled_at, sig.status = ts.fill, utcnow(), "ACTIVE"
            if ts.status == "CLOSED":
                sig.status = "CLOSED"
                sig.closed_at = sig.closed_at or utcnow()
                sig.outcome = ts.outcome
                sig.result_r = round(ts.net_r, 3) if ts.fill is not None else None
            for et, px in events:
                s.add(SignalEvent(signal_id=sid, type=et, price=px))
            pt = s.scalar(select(PaperTrade).where(PaperTrade.signal_id == sid))
            if pt:
                if ts.fill is not None and pt.entry is None:
                    pt.entry, pt.status, pt.opened_at = ts.fill, "OPEN", utcnow()
                    pt.notional = pt.qty * ts.fill
                    pt.margin = pt.notional / pt.leverage
                risk_dist = abs((ts.fill or pt.stop_loss) - pt.stop_loss) if ts.fill else 0
                pt.fees_usd = round(ts.fee_r * pt.qty * risk_dist, 6) if ts.fill else 0
                pt.pnl_usd = round(ts.net_r * pt.qty * risk_dist, 6) if ts.fill else 0
                if ts.status == "CLOSED":
                    pt.status = "CLOSED" if ts.fill is not None else "CANCELLED"
                    pt.outcome = ts.outcome
                    pt.r_multiple = round(ts.net_r, 3) if ts.fill is not None else None
                    pt.closed_at = utcnow()
            for et, px in events:
                msgs.append(format_event(sig, et, px))
        for m in msgs:
            await self.telegram.send(m)
        if events:
            await hub.broadcast("signal_update", {"id": sid, "events": [e[0] for e in events]})
