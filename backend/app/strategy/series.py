"""Candle series with causal indicators.

Every indicator value at index i only uses data from bars <= i, so slicing a
precomputed series at `end` can never leak future information. Swing pivots
need `L` bars on the right; a pivot at i is only *known* at bar i + L and
the engine enforces that (see `pivots_known`).
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field

from ..okx.client import Candle


def ema(values: list[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) < n:
        return out
    k = 2 / (n + 1)
    prev = sum(values[:n]) / n
    out[n - 1] = prev
    for i in range(n, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def sma(values: list[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    s = 0.0
    for i, v in enumerate(values):
        s += v
        if i >= n:
            s -= values[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def rsi(closes: list[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    if len(closes) <= n:
        return out
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def atr(h: list[float], l: list[float], c: list[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(c)
    if len(c) <= n:
        return out
    tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, len(c))]
    prev = sum(tr[1:n + 1]) / n
    out[n] = prev
    for i in range(n + 1, len(c)):
        prev = (prev * (n - 1) + tr[i]) / n
        out[i] = prev
    return out


@dataclass
class Series:
    bar: str
    bar_ms: int
    ts: list[int]
    o: list[float]
    h: list[float]
    l: list[float]
    c: list[float]
    v: list[float]
    ema_fast: list[float | None] = field(default_factory=list)
    ema_slow: list[float | None] = field(default_factory=list)
    rsi: list[float | None] = field(default_factory=list)
    atr: list[float | None] = field(default_factory=list)
    vol_sma: list[float | None] = field(default_factory=list)
    piv_hi: list[int] = field(default_factory=list)  # indices of swing highs
    piv_lo: list[int] = field(default_factory=list)
    swing_len: int = 3

    @classmethod
    def build(cls, bar: str, bar_ms: int, candles: list[Candle], *, ema_fast: int, ema_slow: int,
              rsi_n: int, atr_n: int, vol_n: int, swing_len: int) -> "Series":
        s = cls(bar, bar_ms, [x.ts for x in candles], [x.o for x in candles], [x.h for x in candles],
                [x.l for x in candles], [x.c for x in candles], [x.v for x in candles], swing_len=swing_len)
        s.ema_fast = ema(s.c, ema_fast)
        s.ema_slow = ema(s.c, ema_slow)
        s.rsi = rsi(s.c, rsi_n)
        s.atr = atr(s.h, s.l, s.c, atr_n)
        s.vol_sma = sma(s.v, vol_n)
        L = swing_len
        n = len(s.c)
        for i in range(L, n - L):
            hi = s.h[i]
            if hi > max(s.h[i - L:i]) and hi >= max(s.h[i + 1:i + L + 1]):
                s.piv_hi.append(i)
            lo = s.l[i]
            if lo < min(s.l[i - L:i]) and lo <= min(s.l[i + 1:i + L + 1]):
                s.piv_lo.append(i)
        return s

    _mirror: "Series | None" = field(default=None, repr=False, compare=False)

    def mirrored(self) -> "Series":
        """Price-negated copy used to evaluate SHORT setups with the LONG logic.

        Negating prices turns highs into lows (h' = -l, l' = -h), swing highs into
        swing lows, EMA' = -EMA and RSI' = 100 - RSI. ATR and volume are unchanged.
        """
        if self._mirror is None:
            neg = lambda xs: [None if x is None else -x for x in xs]  # noqa: E731
            m = Series(self.bar, self.bar_ms, self.ts, neg(self.o), neg(self.l), neg(self.h), neg(self.c), self.v,
                       ema_fast=neg(self.ema_fast), ema_slow=neg(self.ema_slow),
                       rsi=[None if x is None else 100 - x for x in self.rsi],
                       atr=self.atr, vol_sma=self.vol_sma, piv_hi=self.piv_lo, piv_lo=self.piv_hi,
                       swing_len=self.swing_len)
            m._mirror = self
            self._mirror = m
        return self._mirror

    def __len__(self) -> int:
        return len(self.c)

    def close_time(self, i: int) -> int:
        return self.ts[i] + self.bar_ms

    def index_at(self, t_ms: int) -> int:
        """Index of the last candle fully closed at time t_ms (-1 if none)."""
        # close_time(i) <= t  <=>  ts[i] <= t - bar_ms
        return bisect_right(self.ts, t_ms - self.bar_ms) - 1

    def piv_range(self, kind: str, lo: int, hi: int) -> list[int]:
        """Pivot indices i with lo <= i <= hi (bisect, O(log n))."""
        src = self.piv_hi if kind == "hi" else self.piv_lo
        return src[bisect_left(src, lo):bisect_right(src, hi)]

    def pivots_known(self, kind: str, end: int, before: int | None = None) -> list[int]:
        """Pivot indices confirmed by bar `end` (i + L <= end), optionally with index < before."""
        src = self.piv_hi if kind == "hi" else self.piv_lo
        lim = end - self.swing_len
        if before is not None:
            lim = min(lim, before - 1)
        return [i for i in src if i <= lim]
