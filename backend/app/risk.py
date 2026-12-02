"""Risk management: position sizing from stop distance, daily limits, kill switch."""
from __future__ import annotations

import math
from datetime import datetime, timezone

from sqlalchemy import select

from .db import session_scope
from .models import Signal
from .settings_store import RiskSettings

LEVERAGE_WARNING = (
    "200x leverage is extremely dangerous: a ~0.5% move against you can liquidate the position. "
    "Leverage does not change your risk per trade if size is set from the stop - it only changes the margin locked "
    "and how close liquidation is. Use the lowest leverage that fits your margin."
)


def position_size(*, balance: float, risk_pct: float, entry: float, stop: float, leverage: float,
                  taker_fee_pct: float, ct_val: float | None = None, lot_sz: float | None = None,
                  min_sz: float | None = None, tps: list[float] | None = None, max_risk_pct: float = 1.0,
                  mmr_pct: float = 0.4) -> dict:
    """Size a position so that hitting the stop loses `risk_pct` of `balance` (before fees).

    Size is derived ONLY from the entry->stop distance. Leverage affects margin, not risk.
    """
    warnings: list[str] = []
    if entry <= 0 or stop <= 0 or entry == stop:
        raise ValueError("entry and stop must be positive and different")
    if balance <= 0:
        raise ValueError("balance must be positive")
    if risk_pct > max_risk_pct:
        warnings.append(f"Risk {risk_pct}% exceeds your maximum {max_risk_pct}% - capped.")
        risk_pct = max_risk_pct
    direction = "LONG" if stop < entry else "SHORT"
    dist = abs(entry - stop)
    dist_pct = dist / entry * 100
    risk_usd = balance * risk_pct / 100
    qty = risk_usd / dist
    contracts = None
    if ct_val:
        contracts = qty / ct_val
        if lot_sz:
            contracts = math.floor(contracts / lot_sz) * lot_sz
            contracts = round(contracts, 10)
        if min_sz and contracts < min_sz:
            warnings.append(
                f"Position ({qty / ct_val:.4f} contracts) is below OKX minimum size {min_sz}. "
                "Do not round up - that would exceed your risk. Skip this trade or use a larger account.")
        qty = contracts * ct_val
    notional = qty * entry
    margin = notional / leverage
    fee_rate = taker_fee_pct / 100
    fees = notional * fee_rate * 2
    actual_risk = qty * dist
    # Approximate isolated-margin liquidation distance.
    liq_dist_pct = max(0.0, 100 / leverage - mmr_pct)
    if liq_dist_pct <= dist_pct:
        warnings.append(
            f"Stop is {dist_pct:.2f}% away but estimated liquidation at {leverage:g}x is ~{liq_dist_pct:.2f}% away: "
            "you would be liquidated before the stop. Lower the leverage.")
    if margin > balance:
        warnings.append("Required margin exceeds account balance - lower position or raise leverage within reason.")
    if leverage >= 50:
        warnings.append(LEVERAGE_WARNING)
    rewards = []
    for tp in tps or []:
        rr = abs(tp - entry) / dist
        rewards.append({"tp": tp, "rr": round(rr, 2), "reward_usd": round(qty * abs(tp - entry), 4)})
    liq_price = entry * (1 - liq_dist_pct / 100) if direction == "LONG" else entry * (1 + liq_dist_pct / 100)
    return {
        "direction": direction,
        "account_equity": round(balance, 2),
        "risk_pct": risk_pct,
        "dollar_risk": round(risk_usd, 4),
        "position_size": round(qty, 8),
        "contracts": contracts,
        "notional_value": round(notional, 4),
        "required_margin": round(margin, 4),
        "leverage": leverage,
        "estimated_fees": round(fees, 4),
        "stop_distance": round(dist, 8),
        "stop_distance_pct": round(dist_pct, 4),
        "potential_loss": round(actual_risk + fees, 4),
        "potential_rewards": rewards,
        "est_liquidation_price": round(liq_price, 8),
        "margin_mode_recommendation": "isolated",
        "warnings": warnings,
    }


def today_utc() -> datetime:
    n = datetime.now(timezone.utc)
    return n.replace(hour=0, minute=0, second=0, microsecond=0)


def daily_state(risk: RiskSettings) -> dict:
    """Usage of today's limits (UTC day) and whether the kill switch is engaged."""
    start = today_utc()
    with session_scope() as s:
        issued = s.scalars(select(Signal).where(Signal.created_at >= start)).all()
        closed = s.scalars(
            select(Signal).where(Signal.closed_at >= start, Signal.result_r.is_not(None)).order_by(Signal.closed_at)
        ).all()
        traded = [x for x in issued if x.outcome not in ("ENTRY_INVALID",)]
        realized_r = sum(x.result_r or 0 for x in closed)
        loss_pct = -sum((x.result_r or 0) * x.risk_pct for x in closed)  # % of account (positive = loss)
        consec = 0
        for x in reversed(closed):
            if (x.result_r or 0) < -0.05:
                consec += 1
            else:
                break
    reasons = []
    if loss_pct >= risk.daily_max_loss_pct:
        reasons.append(f"daily loss limit reached ({loss_pct:.2f}% >= {risk.daily_max_loss_pct}%)")
    if len(traded) >= risk.max_trades_per_day:
        reasons.append(f"max trades per day reached ({len(traded)}/{risk.max_trades_per_day})")
    if consec >= risk.max_consecutive_losses:
        reasons.append(f"{consec} consecutive losses today (max {risk.max_consecutive_losses})")
    return {
        "date_utc": start.date().isoformat(),
        "signals_today": len(issued),
        "trades_today": len(traded),
        "realized_r_today": round(realized_r, 3),
        "daily_loss_pct": round(max(loss_pct, 0), 3),
        "consecutive_losses": consec,
        "kill_switch": loss_pct >= risk.daily_max_loss_pct,
        "blocked": bool(reasons),
        "block_reasons": reasons,
    }
