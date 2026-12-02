import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.okx.client import Candle  # noqa: E402
from app.risk import position_size  # noqa: E402
from app.settings_store import BAR_MS, BotSettings  # noqa: E402
from app.strategy.engine import Frames, evaluate  # noqa: E402
from app.strategy.series import Series, ema, rsi  # noqa: E402
from app.strategy.trade import TradeState  # noqa: E402


def _series(bar, candles, cfg):
    st = cfg.strategy
    return Series.build(bar, BAR_MS[bar], candles, ema_fast=st.ema_fast, ema_slow=st.ema_slow, rsi_n=st.rsi_period,
                        atr_n=st.atr_period, vol_n=st.volume_sma, swing_len=st.swing_length)


def _walk(n, bar, start=1_700_000_000_000, seed=1, p0=100.0):
    rnd = random.Random(seed)
    out, p = [], p0
    for i in range(n):
        o = p
        c = max(1.0, o * (1 + rnd.gauss(0, 0.006)))
        h = max(o, c) * (1 + abs(rnd.gauss(0, 0.002)))
        l = min(o, c) * (1 - abs(rnd.gauss(0, 0.002)))
        out.append(Candle(start + i * BAR_MS[bar], o, h, l, c, 100 + rnd.random() * 100))
        p = c
    return out


def _aggregate(base, bar_from, bar_to):
    k = BAR_MS[bar_to] // BAR_MS[bar_from]
    out = []
    for i in range(0, len(base) - k + 1, k):
        g = base[i:i + k]
        out.append(Candle(g[0].ts, g[0].o, max(x.h for x in g), min(x.l for x in g), g[-1].c, sum(x.v for x in g)))
    return out


def test_indicators_basic():
    assert ema([1, 2, 3, 4, 5], 3)[2] == 2
    r = rsi([float(i) for i in range(30)], 14)
    assert r[-1] == 100.0


def test_no_lookahead_engine():
    """Evaluating at time t on the full history must equal evaluating on history truncated at t."""
    cfg = BotSettings()
    base = _walk(12 * 24 * 80, "5m", seed=7)  # 80 days of 5m
    tfs = {"entry": "5m", "setup": "15m", "trend": "1H", "major": "4H"}
    data = {r: (base if b == "5m" else _aggregate(base, "5m", b)) for r, b in tfs.items()}
    full = Frames(*(_series(tfs[r], data[r], cfg) for r in ("setup", "trend", "major", "entry")))
    rnd = random.Random(3)
    E = full.entry
    for _ in range(25):
        i = rnd.randrange(len(E) - 3000, len(E) - 1)
        t = E.close_time(i)
        a = evaluate("TEST", full, t, cfg)
        cut = {r: [c for c in data[r] if c.ts + BAR_MS[tfs[r]] <= t] for r in data}
        trunc = Frames(*(_series(tfs[r], cut[r], cfg) for r in ("setup", "trend", "major", "entry")))
        b = evaluate("TEST", trunc, t, cfg)
        assert (a.stage, a.direction, a.setup_key, a.score, a.stop_loss, a.tps) == \
               (b.stage, b.direction, b.setup_key, b.score, b.stop_loss, b.tps)


def test_position_size_uses_stop_distance_not_leverage():
    a = position_size(balance=200, risk_pct=0.5, entry=100, stop=98, leverage=5, taker_fee_pct=0.05)
    b = position_size(balance=200, risk_pct=0.5, entry=100, stop=98, leverage=50, taker_fee_pct=0.05)
    assert a["dollar_risk"] == 1.0
    assert a["position_size"] == pytest.approx(0.5)
    assert a["position_size"] == b["position_size"]
    assert b["required_margin"] < a["required_margin"]


def test_position_size_caps_risk_and_warns_liquidation():
    r = position_size(balance=200, risk_pct=3, entry=100, stop=95, leverage=200, taker_fee_pct=0.05, max_risk_pct=1)
    assert r["risk_pct"] == 1
    assert any("liquidated before the stop" in w for w in r["warnings"])
    assert any("extremely dangerous" in w for w in r["warnings"])


def test_trade_state_tp_then_breakeven():
    t = TradeState("LONG", 100, 98, [104, 106, 108], fee_rate=0, slippage=0)
    t.open(100, market=False)
    assert t.on_bar(104.5, 99.5) == [("TP1", 104)]
    assert t.current_stop == 100
    ev = t.on_bar(101, 99.9)
    assert ev[0][0] == "BREAKEVEN_STOP"
    assert t.net_r == pytest.approx(2 / 3)
    assert t.outcome == "WIN"


def test_trade_state_stop_first_when_both_hit():
    t = TradeState("SHORT", 100, 102, [96, 94, 92], fee_rate=0.0005, slippage=0)
    t.open(100, market=False)
    t.on_bar(103, 95)
    assert t.status == "CLOSED" and t.exit_reason == "STOP"
    assert t.net_r < -1


def test_limit_entry_invalid_when_tp1_first():
    t = TradeState("LONG", 100, 98, [104, 106, 108], fee_rate=0, slippage=0)
    t.on_bar(104.2, 100.5)
    assert t.outcome == "ENTRY_INVALID" and t.fill is None
