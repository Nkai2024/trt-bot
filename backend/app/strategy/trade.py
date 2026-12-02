"""Trade lifecycle shared by the live signal tracker, paper trading and the backtester.

Management model (documented in README):
  * Planned entry: MARKET (fill at confirmation price) or LIMIT (fill when price returns to the zone).
  * Exits: 1/3 at TP1, 1/3 at TP2, 1/3 at TP3. Stop moves to break-even after TP1 (configurable).
  * Invalidation: a setup-timeframe close beyond the sweep extreme closes the rest at that close.
  * Conservative bar handling: if one bar touches both the stop and a target, the stop is assumed first.
All values are tracked in R (multiples of the initial entry->stop distance) net of fees and slippage.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

FRACTIONS = (1 / 3, 1 / 3, 1 / 3)


@dataclass
class TradeState:
    direction: str            # LONG / SHORT
    entry: float              # planned entry (limit price for LIMIT mode)
    stop: float
    tps: list
    fee_rate: float           # taker fee as a fraction (0.0005 = 0.05%)
    slippage: float           # fraction applied against us on market fills/stops
    move_be: bool = True
    status: str = "PENDING"   # PENDING / OPEN / CLOSED
    fill: float | None = None
    current_stop: float | None = None
    remaining: float = 1.0
    gross_r: float = 0.0
    fee_r: float = 0.0
    funding_r: float = 0.0
    hits: list = field(default_factory=lambda: [False, False, False])
    outcome: str | None = None
    exit_reason: str | None = None

    @property
    def sign(self) -> int:
        return 1 if self.direction == "LONG" else -1

    @property
    def risk(self) -> float:
        return abs((self.fill if self.fill is not None else self.entry) - self.stop)

    @property
    def net_r(self) -> float:
        return self.gross_r - self.fee_r - self.funding_r

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "TradeState":
        return cls(**d)

    # ------------------------------------------------------------------
    def open(self, price: float, market: bool) -> list[tuple[str, float]]:
        px = price * (1 + self.sign * self.slippage) if market else price
        self.fill = px
        self.current_stop = self.stop
        self.status = "OPEN"
        self.fee_r += self.fee_rate * px / self.risk
        return [("FILLED", px)]

    def _exit(self, frac: float, px: float) -> None:
        self.gross_r += frac * self.sign * (px - self.fill) / self.risk
        self.fee_r += frac * self.fee_rate * px / self.risk
        self.remaining = max(0.0, self.remaining - frac)

    def _close(self, reason: str) -> None:
        self.status = "CLOSED"
        self.exit_reason = reason
        # Outcome is judged on net R; exit_reason keeps why it closed (STOP, TP3, INVALIDATED, TIME_EXIT...).
        n = self.net_r
        self.outcome = "WIN" if n > 0.05 else "LOSS" if n < -0.05 else "BREAKEVEN"

    def on_bar(self, high: float, low: float) -> list[tuple[str, float]]:
        """Process one bar's range. Returns events [(type, price)]."""
        ev: list[tuple[str, float]] = []
        if self.status == "PENDING":
            # Limit order: filled if the bar trades through the planned entry.
            touched = low <= self.entry if self.sign > 0 else high >= self.entry
            stop_hit = low <= self.stop if self.sign > 0 else high >= self.stop
            if touched:
                ev += self.open(self.entry, market=False)
                # If the stop was also hit in this bar, assume the worst.
                if stop_hit:
                    px = self.stop * (1 - self.sign * self.slippage)
                    self._exit(self.remaining, px)
                    self._close("STOP")
                    ev.append(("STOP_LOSS", px))
                return ev
            if stop_hit:
                self.status, self.outcome, self.exit_reason = "CLOSED", "INVALIDATED", "INVALIDATED_BEFORE_FILL"
                ev.append(("INVALIDATED", self.stop))
                return ev
            if self.tps and (high >= self.tps[0] if self.sign > 0 else low <= self.tps[0]):
                self.status, self.outcome, self.exit_reason = "CLOSED", "ENTRY_INVALID", "TP1_BEFORE_FILL"
                ev.append(("ENTRY_INVALID", self.tps[0]))
            return ev
        if self.status != "OPEN":
            return ev
        stop_hit = low <= self.current_stop if self.sign > 0 else high >= self.current_stop
        if stop_hit:
            be = self.hits[0] and self.move_be
            px = self.current_stop * (1 - self.sign * self.slippage)
            self._exit(self.remaining, px)
            self._close("BREAKEVEN_STOP" if be else "STOP")
            ev.append(("BREAKEVEN_STOP" if be else "STOP_LOSS", px))
            return ev
        for i, tp in enumerate(self.tps):
            if self.hits[i]:
                continue
            reached = high >= tp if self.sign > 0 else low <= tp
            if not reached:
                break
            self.hits[i] = True
            self._exit(FRACTIONS[i] if i < 2 else self.remaining, tp)
            ev.append((f"TP{i + 1}", tp))
            if i == 0 and self.move_be:
                self.current_stop = self.fill
        if all(self.hits):
            self._close("TP3")
        return ev

    def close_at(self, price: float, reason: str) -> list[tuple[str, float]]:
        if self.status == "PENDING":
            self.status, self.outcome, self.exit_reason = "CLOSED", "ENTRY_INVALID" if reason == "TIME_EXIT" else "INVALIDATED", reason
            return [("ENTRY_INVALID" if reason == "TIME_EXIT" else "INVALIDATED", price)]
        if self.status != "OPEN":
            return []
        px = price * (1 - self.sign * self.slippage)
        self._exit(self.remaining, px)
        self._close(reason)
        return [(reason, px)]

    def apply_funding(self, rate: float, mark: float) -> None:
        """Funding payment on the remaining position (longs pay positive rates)."""
        if self.status == "OPEN" and self.remaining > 0:
            self.funding_r += self.sign * rate * mark * self.remaining / self.risk
