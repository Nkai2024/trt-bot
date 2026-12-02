"""Performance statistics shared by paper trading and backtests. Only real recorded trades are used."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone

MIN_MEANINGFUL_TRADES = 100


def _pf(rs: list[float]) -> float | None:
    gains = sum(r for r in rs if r > 0)
    losses = -sum(r for r in rs if r < 0)
    if losses == 0:
        return None if gains == 0 else float("inf")
    return gains / losses


def summarize(rs: list[float], pnls: list[float] | None = None, start_balance: float | None = None) -> dict:
    n = len(rs)
    wins = [r for r in rs if r > 0.05]
    losses = [r for r in rs if r < -0.05]
    pf = _pf(rs)
    # drawdown in R (and in $ if pnl given)
    peak = cum = 0.0
    mdd_r = 0.0
    for r in rs:
        cum += r
        peak = max(peak, cum)
        mdd_r = max(mdd_r, peak - cum)
    out = {
        "trades": n,
        "wins": len(wins),
        "losses": len(losses),
        "breakeven": n - len(wins) - len(losses),
        "win_rate": round(len(wins) / n * 100, 2) if n else None,
        "profit_factor": (None if pf is None else ("inf" if pf == float("inf") else round(pf, 3))),
        "total_r": round(sum(rs), 3),
        "avg_r": round(sum(rs) / n, 3) if n else None,
        "expectancy_r": round(sum(rs) / n, 3) if n else None,
        "avg_win_r": round(sum(wins) / len(wins), 3) if wins else None,
        "avg_loss_r": round(sum(losses) / len(losses), 3) if losses else None,
        "max_drawdown_r": round(mdd_r, 3),
    }
    if pnls is not None and start_balance:
        eq = peak_eq = start_balance
        mdd = 0.0
        for p in pnls:
            eq += p
            peak_eq = max(peak_eq, eq)
            mdd = max(mdd, (peak_eq - eq) / peak_eq * 100 if peak_eq > 0 else 0)
        out.update(net_pnl=round(sum(pnls), 4), net_return_pct=round(sum(pnls) / start_balance * 100, 3),
                   max_drawdown_pct=round(mdd, 3), end_balance=round(eq, 4))
    return out


def breakdown(trades: list[dict]) -> dict:
    """trades: dicts with r, pnl (optional), direction, inst_id, setup_tf, closed_at (datetime or iso)."""

    def group(keyf):
        g: dict[str, list[float]] = defaultdict(list)
        for t in trades:
            g[keyf(t)].append(t["r"])
        return {k: summarize(v) for k, v in sorted(g.items())}

    def dt(t) -> datetime:
        c = t["closed_at"]
        if isinstance(c, str):
            c = datetime.fromisoformat(c)
        if c.tzinfo is None:
            c = c.replace(tzinfo=timezone.utc)
        return c.astimezone(timezone.utc)

    def series(fmt_key):
        g: dict[str, dict] = {}
        for t in sorted(trades, key=dt):
            k = fmt_key(dt(t))
            e = g.setdefault(k, {"period": k, "r": 0.0, "pnl": 0.0, "trades": 0})
            e["r"] = round(e["r"] + t["r"], 3)
            e["pnl"] = round(e["pnl"] + (t.get("pnl") or 0), 4)
            e["trades"] += 1
        return list(g.values())

    return {
        "by_direction": group(lambda t: t["direction"]),
        "by_instrument": group(lambda t: t["inst_id"]),
        "by_timeframe": group(lambda t: t["setup_tf"]),
        "daily": series(lambda d: d.strftime("%Y-%m-%d")),
        "weekly": series(lambda d: f"{d.isocalendar().year}-W{d.isocalendar().week:02d}"),
        "monthly": series(lambda d: d.strftime("%Y-%m")),
    }


def report(trades: list[dict], start_balance: float | None = None) -> dict:
    trades = sorted(trades, key=lambda t: str(t["closed_at"]))
    rs = [t["r"] for t in trades]
    pnls = [t.get("pnl") or 0 for t in trades] if start_balance else None
    out = {"summary": summarize(rs, pnls, start_balance), **breakdown(trades)}
    out["sample_size_ok"] = len(trades) >= MIN_MEANINGFUL_TRADES
    out["sample_note"] = (None if out["sample_size_ok"] else
                          f"Only {len(trades)} completed trades. At least {MIN_MEANINGFUL_TRADES} are needed before "
                          "these statistics mean anything.")
    return out
