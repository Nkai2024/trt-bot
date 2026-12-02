"""OKX API V5 public market-data client (no API keys).

Docs: https://www.okx.com/docs-v5/en/
- Rate limiting: per-endpoint token bucket using OKX's published limits.
- Retries with exponential backoff on network errors, HTTP 429/5xx and OKX code 50011.
- Time sync against /api/v5/public/time.
- Candle validation: only confirmed candles, ascending, sane OHLC, no stale data.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

import httpx

from ..settings_store import BAR_MS

log = logging.getLogger("trt.okx")


class OKXError(Exception):
    pass


class DataValidationError(OKXError):
    pass


@dataclass(slots=True)
class Candle:
    ts: int      # open time, ms UTC
    o: float
    h: float
    l: float
    c: float
    v: float     # volume in contracts


class _Bucket:
    """Token bucket: `rate` requests per `per` seconds."""

    def __init__(self, rate: int, per: float):
        self.capacity = rate
        self.tokens = float(rate)
        self.fill = rate / per
        self.t = time.monotonic()
        self.lock = asyncio.Lock()

    async def take(self) -> None:
        async with self.lock:
            while True:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.t) * self.fill)
                self.t = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                await asyncio.sleep((1 - self.tokens) / self.fill)


# Published limits (requests / 2s). We stay a little under them.
_LIMITS = {
    "/api/v5/market/tickers": (18, 2.0),
    "/api/v5/market/ticker": (18, 2.0),
    "/api/v5/market/candles": (36, 2.0),
    "/api/v5/market/history-candles": (18, 2.0),
    "/api/v5/public/instruments": (18, 2.0),
    "/api/v5/public/funding-rate": (18, 2.0),
    "/api/v5/public/funding-rate-history": (9, 2.0),
    "/api/v5/public/open-interest": (18, 2.0),
    "/api/v5/public/time": (9, 2.0),
}


class OKXClient:
    def __init__(self, base_url: str = "https://www.okx.com", timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout,
            headers={"User-Agent": "trt-bot/1.0", "Accept": "application/json"},
        )
        self._buckets = {k: _Bucket(*v) for k, v in _LIMITS.items()}
        self.time_offset_ms: int = 0  # server - local
        self.last_ok: float | None = None
        self.consecutive_failures = 0

    async def close(self) -> None:
        await self._client.aclose()

    def now_ms(self) -> int:
        return int(time.time() * 1000) + self.time_offset_ms

    async def _get(self, path: str, params: dict | None = None, retries: int = 4) -> list:
        bucket = self._buckets.get(path)
        delay = 0.5
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            if bucket:
                await bucket.take()
            try:
                r = await self._client.get(path, params=params)
                if r.status_code == 429 or r.status_code >= 500:
                    raise OKXError(f"HTTP {r.status_code} on {path}")
                r.raise_for_status()
                body = r.json()
                code = str(body.get("code", ""))
                if code == "50011":  # rate limit
                    raise OKXError(f"rate limited on {path}")
                if code != "0":
                    # Non-retryable API error (bad instId etc.)
                    raise OKXError(f"OKX error {code}: {body.get('msg')} on {path} {params}")
                self.last_ok = time.time()
                self.consecutive_failures = 0
                return body.get("data", [])
            except (httpx.HTTPError, OKXError, ValueError) as e:
                last_exc = e
                retryable = not (isinstance(e, OKXError) and str(e).startswith("OKX error"))
                if not retryable or attempt == retries:
                    break
                log.warning("OKX request failed (%s), retry %d in %.1fs", e, attempt + 1, delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 8)
        self.consecutive_failures += 1
        raise OKXError(str(last_exc))

    # ---- endpoints -------------------------------------------------------
    async def sync_time(self) -> int:
        t0 = time.time() * 1000
        data = await self._get("/api/v5/public/time")
        t1 = time.time() * 1000
        server = int(data[0]["ts"])
        self.time_offset_ms = int(server - (t0 + t1) / 2)
        return self.time_offset_ms

    async def instruments(self) -> list[dict]:
        return await self._get("/api/v5/public/instruments", {"instType": "SWAP"})

    async def tickers(self) -> list[dict]:
        return await self._get("/api/v5/market/tickers", {"instType": "SWAP"})

    async def funding_rate(self, inst_id: str) -> dict | None:
        data = await self._get("/api/v5/public/funding-rate", {"instId": inst_id})
        return data[0] if data else None

    async def funding_rate_history(self, inst_id: str, after: int | None = None, limit: int = 100) -> list[dict]:
        p: dict = {"instId": inst_id, "limit": str(limit)}
        if after:
            p["after"] = str(after)
        return await self._get("/api/v5/public/funding-rate-history", p)

    async def open_interest(self) -> list[dict]:
        return await self._get("/api/v5/public/open-interest", {"instType": "SWAP"})

    async def candles(self, inst_id: str, bar: str, limit: int = 300) -> list[Candle]:
        """Most recent candles (max 300). Returns CONFIRMED candles only, oldest first."""
        raw = await self._get("/api/v5/market/candles", {"instId": inst_id, "bar": bar, "limit": str(min(limit, 300))})
        return self._parse(raw, inst_id, bar, check_fresh=True)

    async def history_candles(self, inst_id: str, bar: str, start_ms: int, end_ms: int | None = None,
                              progress=None) -> list[Candle]:
        """Paginate /history-candles backwards until start_ms. Oldest first, confirmed only."""
        out: dict[int, Candle] = {}
        after = str(end_ms) if end_ms else None
        while True:
            p = {"instId": inst_id, "bar": bar, "limit": "100"}
            if after:
                p["after"] = after
            raw = await self._get("/api/v5/market/history-candles", p)
            if not raw:
                break
            batch = self._parse(raw, inst_id, bar, check_fresh=False)
            for c in batch:
                out[c.ts] = c
            oldest = min(int(r[0]) for r in raw)
            if progress:
                progress(len(out))
            if oldest <= start_ms:
                break
            after = str(oldest)
        return [out[k] for k in sorted(out) if k >= start_ms]

    # ---- validation ------------------------------------------------------
    def _parse(self, raw: list, inst_id: str, bar: str, check_fresh: bool) -> list[Candle]:
        candles: list[Candle] = []
        for r in raw:
            if len(r) >= 9 and r[8] != "1":
                continue  # unconfirmed (still forming) candle -> never used for signals
            try:
                c = Candle(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]))
            except (ValueError, IndexError) as e:
                raise DataValidationError(f"{inst_id} {bar}: malformed candle {r}") from e
            if min(c.o, c.h, c.l, c.c) <= 0 or c.h < max(c.o, c.c) or c.l > min(c.o, c.c) or c.v < 0:
                raise DataValidationError(f"{inst_id} {bar}: invalid OHLC at {c.ts}")
            candles.append(c)
        candles.sort(key=lambda x: x.ts)
        step = BAR_MS[bar]
        # Duplicate / misaligned timestamps indicate unreliable data.
        for a, b in zip(candles, candles[1:]):
            if b.ts - a.ts <= 0 or (b.ts - a.ts) % step != 0:
                raise DataValidationError(f"{inst_id} {bar}: inconsistent candle timestamps")
        if check_fresh and candles:
            last_close = candles[-1].ts + step
            age = self.now_ms() - last_close
            if age > 2 * step + 60_000:
                raise DataValidationError(f"{inst_id} {bar}: stale data (last close {age // 1000}s ago)")
        return candles
