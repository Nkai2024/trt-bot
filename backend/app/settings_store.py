"""User-editable bot settings, persisted in the database as one JSON document."""
from __future__ import annotations

import threading

from pydantic import BaseModel, Field, field_validator, model_validator

from .db import session_scope
from .models import Setting

VALID_BARS = ["1m", "3m", "5m", "15m", "30m", "1H", "2H", "4H", "6H", "12H", "1D"]

BAR_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
    "1H": 3_600_000, "2H": 7_200_000, "4H": 14_400_000, "6H": 21_600_000,
    "12H": 43_200_000, "1D": 86_400_000,
}

DEFAULT_WATCHLIST = [
    "BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP",
    "BNB-USDT-SWAP", "XRP-USDT-SWAP", "DOGE-USDT-SWAP",
]


class Timeframes(BaseModel):
    major: str = "4H"   # major trend + key liquidity
    trend: str = "1H"   # trend alignment / reversal context
    setup: str = "15m"  # setup + structure break
    entry: str = "5m"   # entry confirmation

    @field_validator("major", "trend", "setup", "entry")
    @classmethod
    def _valid(cls, v: str) -> str:
        if v not in VALID_BARS:
            raise ValueError(f"timeframe must be one of {VALID_BARS}")
        return v

    @model_validator(mode="after")
    def _ordered(self):
        if not (BAR_MS[self.entry] <= BAR_MS[self.setup] <= BAR_MS[self.trend] <= BAR_MS[self.major]):
            raise ValueError("timeframes must be ordered entry <= setup <= trend <= major")
        return self


class StrategySettings(BaseModel):
    min_score: int = Field(75, ge=60, le=100)
    rsi_period: int = Field(14, ge=2, le=50)
    rsi_divergence_min: float = Field(2.0, ge=0, le=20)
    ema_fast: int = Field(21, ge=2, le=200)
    ema_slow: int = Field(50, ge=5, le=400)
    atr_period: int = Field(14, ge=2, le=100)
    swing_length: int = Field(3, ge=2, le=10)
    sweep_lookback: int = Field(40, ge=10, le=200)        # setup-TF bars searched for a sweep
    liquidity_lookback: int = Field(120, ge=20, le=290)   # bars a swing level stays valid liquidity
    reclaim_bars: int = Field(2, ge=0, le=5)              # bars allowed to close back over swept level
    max_bars_to_choch: int = Field(20, ge=3, le=60)
    max_bars_to_retest: int = Field(16, ge=2, le=60)
    displacement_atr: float = Field(1.2, ge=0.5, le=5)
    bos_margin_atr: float = Field(0.1, ge=0, le=2)
    volume_multiplier: float = Field(1.5, ge=1.0, le=5)
    volume_sma: int = Field(20, ge=5, le=100)
    fvg_min_atr: float = Field(0.1, ge=0, le=2)
    level_zone_atr: float = Field(0.25, ge=0.05, le=2)
    max_entry_distance_atr: float = Field(0.5, ge=0, le=3)
    sl_buffer_atr: float = Field(0.3, ge=0, le=3)
    max_sl_atr: float = Field(4.0, ge=0.5, le=15)
    max_sl_pct: float = Field(4.0, ge=0.1, le=20)
    min_atr_pct: float = Field(0.12, ge=0, le=5)
    max_atr_pct: float = Field(3.0, ge=0.1, le=20)
    tp_min_distance_r: float = Field(1.0, ge=0, le=5)
    confirm_fresh_bars: int = Field(2, ge=1, le=6)        # entry-TF bars a confirmation stays actionable
    signal_expiry_bars: int = Field(4, ge=1, le=48)       # setup-TF bars a PENDING entry stays valid
    max_hold_hours: float = Field(48, ge=1, le=720)
    move_sl_to_be_after_tp1: bool = True


class RiskSettings(BaseModel):
    account_balance: float = Field(200.0, gt=0)
    risk_pct: float = Field(0.5, gt=0)
    max_risk_pct: float = Field(1.0, gt=0, le=5)
    daily_max_loss_pct: float = Field(2.0, gt=0, le=20)
    max_trades_per_day: int = Field(3, ge=1, le=50)
    max_consecutive_losses: int = Field(2, ge=1, le=20)
    min_rr: float = Field(2.0, ge=1.0, le=10)
    leverage: float = Field(5.0, ge=1, le=200)
    margin_mode: str = "isolated"
    taker_fee_pct: float = Field(0.05, ge=0, le=1)
    slippage_pct: float = Field(0.02, ge=0, le=1)

    @model_validator(mode="after")
    def _caps(self):
        if self.risk_pct > self.max_risk_pct:
            raise ValueError(f"risk_pct ({self.risk_pct}%) cannot exceed max_risk_pct ({self.max_risk_pct}%)")
        if self.margin_mode not in ("isolated", "cross"):
            raise ValueError("margin_mode must be isolated or cross")
        return self


class ScannerSettings(BaseModel):
    watchlist: list[str] = Field(default_factory=lambda: list(DEFAULT_WATCHLIST))
    auto_select_top: int = Field(0, ge=0, le=30)  # add N most liquid USDT perps to the watchlist
    scan_interval_sec: int = Field(60, ge=15, le=900)
    tracker_interval_sec: int = Field(10, ge=5, le=120)
    min_volume_usd_24h: float = Field(20_000_000, ge=0)
    max_spread_pct: float = Field(0.08, gt=0, le=5)
    max_24h_range_pct: float = Field(25.0, gt=0, le=200)
    min_listing_days: int = Field(14, ge=0, le=365)
    max_abs_funding_pct: float = Field(0.3, gt=0, le=5)
    signals_enabled: bool = True
    paper_trading: bool = True

    @field_validator("watchlist")
    @classmethod
    def _wl(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for inst in v:
            inst = inst.strip().upper()
            if not inst.endswith("-USDT-SWAP"):
                raise ValueError(f"{inst}: only USDT-margined perpetual swaps (XXX-USDT-SWAP) are supported")
            if inst not in out:
                out.append(inst)
        return out


class BotSettings(BaseModel):
    timeframes: Timeframes = Field(default_factory=Timeframes)
    strategy: StrategySettings = Field(default_factory=StrategySettings)
    risk: RiskSettings = Field(default_factory=RiskSettings)
    scanner: ScannerSettings = Field(default_factory=ScannerSettings)


_lock = threading.Lock()
_cache: BotSettings | None = None


def get_settings() -> BotSettings:
    global _cache
    with _lock:
        if _cache is None:
            with session_scope() as s:
                row = s.get(Setting, "bot")
                if row is None:
                    _cache = BotSettings()
                    s.add(Setting(key="bot", value=_cache.model_dump()))
                else:
                    _cache = BotSettings.model_validate(row.value)
        return _cache.model_copy(deep=True)


def save_settings(new: BotSettings) -> BotSettings:
    global _cache
    new = BotSettings.model_validate(new.model_dump())  # re-validate
    with _lock:
        with session_scope() as s:
            row = s.get(Setting, "bot")
            if row is None:
                s.add(Setting(key="bot", value=new.model_dump()))
            else:
                row.value = new.model_dump()
        _cache = new
    return new.model_copy(deep=True)
