"""Telegram Bot API notifications. Token + chat id are stored encrypted (crypto.py)."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

import httpx

from .config import get_env
from .crypto import get_secret

log = logging.getLogger("trt.telegram")


def _fmt_price(x: float | None) -> str:
    if x is None:
        return "-"
    a = abs(x)
    if a >= 1000:
        return f"{x:,.1f}"
    if a >= 1:
        return f"{x:,.4f}".rstrip("0").rstrip(".")
    return f"{x:.6g}"


def _utc(dt: datetime) -> datetime:
    """Stored datetimes are UTC; SQLite returns them naive."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _times(dt: datetime) -> str:
    dt = _utc(dt)
    tzname = get_env().display_timezone
    try:
        if tzname:
            from zoneinfo import ZoneInfo
            local = dt.astimezone(ZoneInfo(tzname))
        else:
            local = dt.astimezone()
        local_s = local.strftime("%Y-%m-%d %H:%M %Z")
    except Exception:  # missing tz database etc.
        local_s = dt.astimezone().strftime("%Y-%m-%d %H:%M")
    return f"{local_s} (local)\n{dt.strftime('%Y-%m-%d %H:%M')} UTC"


def exchange_link(inst_id: str) -> str:
    return f"https://www.okx.com/trade-swap/{inst_id.lower()}"


CHECK_LABELS = [
    ("liquidity_sweep", "Liquidity sweep"), ("choch", "CHoCH"), ("bos", "BOS"), ("displacement", "Displacement"),
    ("volume", "Volume"), ("rsi_divergence", "RSI divergence"), ("retest_confirmed", "Retest"),
    ("fvg", "FVG"), ("htf", "Higher timeframe alignment"), ("ema", "EMA trend"),
]


def format_signal(sig) -> str:
    long = sig.direction == "LONG"
    checks = dict(sig.details.get("checks", {}))
    checks["htf"] = sig.components.get("htf_alignment", 0) >= 10
    conf = "\n".join(f"{'✅' if checks.get(k) else '❌'} {label}" for k, label in CHECK_LABELS)
    grade = {"A+": "A+", "A": "A"}.get(sig.grade, sig.grade)
    ct = "\n⚠️ Countertrend vs higher timeframe - scored conservatively" if sig.details.get("countertrend") else ""
    entry_note = ("Market (price inside zone)" if sig.details.get("entry_mode") == "MARKET"
                  else f"Limit at {_fmt_price(sig.entry_price)} (wait for price to return)")
    return (
        "⚡ TRT BOT — TRUE REVERSAL\n\n"
        f"{'🟢 LONG' if long else '🔴 SHORT'}\n\n"
        f"Instrument: {sig.inst_id}\n"
        f"Setup Grade: {grade}\n"
        f"Score: {sig.score}/100\n"
        f"Timeframe: {sig.setup_tf.upper()}\n"
        f"Trend: {sig.trend_tf.upper()}{ct}\n\n"
        f"Entry Zone:\n{_fmt_price(sig.entry_low)} – {_fmt_price(sig.entry_high)}\n"
        f"Entry: {entry_note}\n\n"
        f"Stop Loss:\n{_fmt_price(sig.stop_loss)}\n\n"
        f"TP1:\n{_fmt_price(sig.tp1)}\n\n"
        f"TP2:\n{_fmt_price(sig.tp2)}\n\n"
        f"TP3:\n{_fmt_price(sig.tp3)}\n\n"
        f"Risk/Reward:\n1:{sig.rr1:g} / 1:{sig.rr2:g} / 1:{sig.rr3:g}\n\n"
        f"Confirmations:\n{conf}\n\n"
        f"Risk:\n{sig.risk_pct:g}% of account\n\n"
        f"Signal time:\n{_times(sig.created_at)}\n\n"
        f"Signal ID: {sig.id}\n"
        f"Expires (if not filled): {_utc(sig.expires_at).strftime('%Y-%m-%d %H:%M')} UTC\n"
        f"Invalidation: {sig.invalidation_text}\n"
        f"Exchange: {exchange_link(sig.inst_id)}\n\n"
        "Signal only - no order was placed. Not financial advice."
    )


EVENT_TEXT = {
    "FILLED": "📥 Entry filled",
    "TP1": "🎯 TP1 reached — stop moved to break-even",
    "TP2": "🎯 TP2 reached",
    "TP3": "🏁 TP3 reached — trade complete",
    "STOP_LOSS": "🛑 Stop loss hit",
    "BREAKEVEN_STOP": "⚪ Stopped at break-even",
    "INVALIDATED": "❌ Setup invalidated",
    "ENTRY_INVALID": "⌛ Entry zone no longer valid — do not enter",
    "TIME_EXIT": "⏱ Max holding time reached — closed",
}


def format_event(sig, ev_type: str, price: float | None, extra: str = "") -> str:
    head = EVENT_TEXT.get(ev_type, ev_type)
    r = f"\nResult: {sig.result_r:+.2f}R" if sig.result_r is not None and sig.status == "CLOSED" else ""
    return (f"{head}\n\n{'🟢' if sig.direction == 'LONG' else '🔴'} {sig.inst_id} {sig.direction}\n"
            f"Signal ID: {sig.id}\nPrice: {_fmt_price(price)}{r}\n{extra}".rstrip())


class TelegramService:
    def __init__(self):
        self._client = httpx.AsyncClient(timeout=15)
        self.last_error: str | None = None

    async def close(self):
        await self._client.aclose()

    def credentials(self) -> tuple[str | None, str | None]:
        return get_secret("telegram_token"), get_secret("telegram_chat_id")

    def configured(self) -> bool:
        t, c = self.credentials()
        return bool(t and c)

    async def send(self, text: str, token: str | None = None, chat_id: str | None = None) -> bool:
        if token is None or chat_id is None:
            token, chat_id = self.credentials()
        if not token or not chat_id:
            return False
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        for attempt in range(3):
            try:
                r = await self._client.post(url, json={"chat_id": chat_id, "text": text,
                                                       "disable_web_page_preview": True})
                if r.status_code == 429:
                    wait = r.json().get("parameters", {}).get("retry_after", 2)
                    await asyncio.sleep(min(wait, 30))
                    continue
                body = r.json()
                if not body.get("ok"):
                    self.last_error = body.get("description", f"HTTP {r.status_code}")
                    log.error("Telegram send failed: %s", self.last_error)
                    return False
                self.last_error = None
                return True
            except (httpx.HTTPError, ValueError) as e:
                self.last_error = str(e).replace(token, "***")
                await asyncio.sleep(1 + attempt)
        log.error("Telegram send failed after retries: %s", self.last_error)
        return False
