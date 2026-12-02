"""TRUE REVERSAL detection engine.

Pure function of *closed* candles: identical code runs live and in the backtest.
Short setups are evaluated by running the long logic on a price-mirrored series
(see Series.mirrored), so both directions share exactly the same rules.

Stages
  NONE        nothing relevant
  SWEEP       liquidity swept + reclaimed, waiting for CHoCH       (developing)
  DEVELOPING  sweep + CHoCH confirmed, waiting for retest/confirm  (developing)
  REJECTED    complete setup but failed a filter (reason given)
  SIGNAL      complete, confirmed, passed every filter
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..settings_store import BotSettings
from .series import Series

STAGE_RANK = {"NONE": 0, "SWEEP": 1, "REJECTED": 2, "DEVELOPING": 3, "SIGNAL": 4}

WEIGHTS = {
    "liquidity_sweep": 15, "rsi_divergence": 10, "volume": 10, "htf_alignment": 15,
    "choch": 15, "bos_displacement": 15, "retest_fvg": 10, "ema": 5, "atr": 5,
}


def grade_for(score: int) -> str:
    if score >= 85:
        return "A+"
    if score >= 75:
        return "A"
    if score >= 60:
        return "WATCH"
    return "NONE"


@dataclass
class SetupResult:
    inst_id: str
    direction: str              # LONG / SHORT
    stage: str = "NONE"
    score: int = 0
    grade: str = "NONE"
    components: dict = field(default_factory=dict)
    checks: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    reject_reason: str | None = None
    setup_key: str | None = None
    setup_tf: str = ""
    trend_tf: str = ""
    sweep_time: int | None = None
    choch_time: int | None = None
    confirm_time: int | None = None
    swept_level: float | None = None
    sweep_extreme: float | None = None
    choch_level: float | None = None
    zone_low: float | None = None
    zone_high: float | None = None
    zone_type: str | None = None
    entry: float | None = None
    entry_mode: str | None = None   # MARKET (price inside zone) or LIMIT (wait for zone)
    stop_loss: float | None = None
    tps: list = field(default_factory=list)
    tp_sources: list = field(default_factory=list)
    rrs: list = field(default_factory=list)
    atr: float | None = None
    atr_pct: float | None = None
    countertrend: bool = False
    htf: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Frames:
    """The four timeframe series (unmirrored) for one instrument."""

    setup: Series
    trend: Series
    major: Series
    entry: Series | None


def evaluate(inst_id: str, fr: Frames, t_ms: int, cfg: BotSettings, live_price: float | None = None) -> SetupResult:
    """Best setup (long or short) using only candles closed at or before t_ms."""
    best: SetupResult | None = None
    for direction in ("LONG", "SHORT"):
        r = _evaluate_dir(inst_id, direction, fr, t_ms, cfg, live_price)
        if best is None or (STAGE_RANK[r.stage], r.score) > (STAGE_RANK[best.stage], best.score):
            best = r
    assert best is not None
    return best


def _evaluate_dir(inst_id: str, direction: str, fr: Frames, t_ms: int, cfg: BotSettings,
                  live_price: float | None) -> SetupResult:
    short = direction == "SHORT"
    S = fr.setup.mirrored() if short else fr.setup
    T = fr.trend.mirrored() if short else fr.trend
    M = fr.major.mirrored() if short else fr.major
    E = (fr.entry.mirrored() if short else fr.entry) if fr.entry is not None else None
    lp = None if live_price is None else (-live_price if short else live_price)

    res = SetupResult(inst_id, direction, setup_tf=S.bar, trend_tf=T.bar)
    r = _long_logic(res, S, T, M, E, t_ms, cfg, lp)
    if short:
        _unmirror(r)
    return r


def _unmirror(r: SetupResult) -> None:
    neg = lambda x: None if x is None else -x  # noqa: E731
    r.swept_level = neg(r.swept_level)
    r.sweep_extreme = neg(r.sweep_extreme)
    r.choch_level = neg(r.choch_level)
    r.zone_low, r.zone_high = neg(r.zone_high), neg(r.zone_low)
    r.entry = neg(r.entry)
    r.stop_loss = neg(r.stop_loss)
    r.tps = [neg(x) for x in r.tps]


# Live mode fetches 300 candles per timeframe; the backtest uses the same window so both see the same structure.
WINDOW = 290


def _unswept_levels(X: Series, end: int, above: float) -> list[float]:
    """Swing highs known at `end`, above `above`, never traded through since (resting liquidity)."""
    out = []
    pivs = X.piv_range("hi", max(0, end - WINDOW), end - X.swing_len)
    run_max = float("-inf")  # max high of bars after the current pivot, up to `end`
    j = end
    for i in reversed(pivs):
        while j > i:
            run_max = max(run_max, X.h[j])
            j -= 1
        lvl = X.h[i]
        if lvl > above and run_max < lvl:
            out.append(lvl)
    return sorted(set(out))


def _long_logic(res: SetupResult, S: Series, T: Series, M: Series, E: Series | None, t_ms: int,
                cfg: BotSettings, lp: float | None) -> SetupResult:
    st, rk = cfg.strategy, cfg.risk
    L = S.swing_len
    eS, eT, eM = S.index_at(t_ms), T.index_at(t_ms), M.index_at(t_ms)
    eE = E.index_at(t_ms) if E is not None else -1
    if eS < 60 or eT < 30 or eM < 10 or S.atr[eS] is None:
        res.notes.append("insufficient candle history")
        return res

    best = res
    lo_known_all = S.piv_lo
    stop = max(eS - st.sweep_lookback, L + 2)
    for s in range(eS, stop - 1, -1):
        cand = _try_sweep(res, S, T, M, E, s, eS, eT, eM, eE, t_ms, cfg, lp, lo_known_all)
        if cand is None:
            continue
        if STAGE_RANK[cand.stage] > STAGE_RANK[best.stage]:
            best = cand
            if cand.stage == "SIGNAL":
                break
    return best


def _try_sweep(base: SetupResult, S, T, M, E, s, eS, eT, eM, eE, t_ms, cfg: BotSettings, lp, lo_piv) -> SetupResult | None:
    st, rk = cfg.strategy, cfg.risk
    L = S.swing_len
    # --- A. liquidity sweep: bar s trades below an untouched, already-confirmed swing low
    swept: list[int] = []
    for p in S.piv_range("lo", max(0, s - st.liquidity_lookback), s - 1 - L):
        lvl = S.l[p]
        if S.l[s] >= lvl:
            continue
        if p + 1 <= s - 1 and min(S.l[p + 1:s]) < lvl:
            continue  # liquidity already taken earlier, s is not the sweep bar
        swept.append(p)
    if not swept:
        return None

    # Close back above the swept level within reclaim_bars (highest swept level that is reclaimed).
    best_p, reclaim = None, None
    for p in sorted(swept, key=lambda i: S.l[i], reverse=True):
        lvl = S.l[p]
        for rbar in range(s, min(s + st.reclaim_bars, eS) + 1):
            if S.c[rbar] > lvl:
                best_p, reclaim = p, rbar
                break
        if best_p is not None:
            break
    if best_p is None:
        return None
    level = S.l[best_p]
    x = min(range(s, reclaim + 1), key=lambda j: S.l[j])  # sweep extreme bar
    extreme = S.l[x]
    if reclaim + 1 <= eS and min(S.l[reclaim + 1:eS + 1]) <= extreme:
        return None  # sweep low broken afterwards -> invalidated

    # --- 1. prior bearish structure
    w0 = max(0, eS - WINDOW)
    hk = S.piv_range("hi", w0, s - 1 - L)
    lk = S.piv_range("lo", w0, s - 1 - L)
    lower_highs = len(hk) >= 2 and S.h[hk[-1]] < S.h[hk[-2]]
    lower_lows = len(lk) >= 2 and S.l[lk[-1]] < S.l[lk[-2]]
    below_ema = S.ema_slow[s - 1] is not None and S.c[s - 1] < S.ema_slow[s - 1]
    if not ((lower_highs and lower_lows) or below_ema):
        return None

    r = SetupResult(base.inst_id, base.direction, setup_tf=S.bar, trend_tf=T.bar)
    r.sweep_time = S.ts[s]
    r.swept_level, r.sweep_extreme = level, extreme
    r.setup_key = f"{base.inst_id}|{base.direction}|{S.bar}|{S.ts[s]}"
    atr_s = S.atr[s] or S.atr[eS]

    # --- 4. rejection on the sweep / reclaim candle
    rej = False
    for j in (s, reclaim):
        rng = S.h[j] - S.l[j]
        if rng > 0:
            wick = min(S.o[j], S.c[j]) - S.l[j]
            if wick / rng >= 0.4 or (S.c[j] - S.l[j]) / rng >= 0.6:
                rej = True
    comp = {k: 0 for k in WEIGHTS}
    chk = {"liquidity_sweep": True, "rejection": rej}
    comp["liquidity_sweep"] = 15 if rej else 10

    # --- B. RSI divergence: lower price low, higher RSI low
    rs_x, rs_p = S.rsi[x], S.rsi[best_p]
    div = rs_x is not None and rs_p is not None and rs_x > rs_p + st.rsi_divergence_min
    chk["rsi_divergence"] = div
    comp["rsi_divergence"] = 10 if div else 0

    # --- E. CHoCH: close above the most recent lower high that existed before the sweep
    hi_before = S.piv_range("hi", w0, min(s - 1, eS - L))
    if not hi_before:
        return None
    ph = hi_before[-1]
    choch_level = S.h[ph]
    r.choch_level = choch_level
    k = None
    for j in range(max(reclaim, ph + L + 1), min(eS, s + st.max_bars_to_choch) + 1):
        if S.c[j] > choch_level:
            k = j
            break
    _score_htf(r, comp, T, M, eT, eM)
    _score_trend_filters(r, comp, chk, S, eS, cfg)
    if k is None:
        if eS - s > st.max_bars_to_choch:
            return None
        r.stage = "SWEEP"
        r.components, r.checks = comp, chk | {"choch": False}
        r.score = sum(comp.values())
        r.grade = grade_for(r.score)
        r.notes.append("liquidity swept, waiting for CHoCH")
        return r
    r.choch_time = S.ts[k]
    chk["choch"] = True
    comp["choch"] = 15

    # --- G/F. displacement + BOS
    leg = [j for j in range(reclaim, k + 1) if S.c[j] > S.o[j]]
    d = max(leg, key=lambda j: S.c[j] - S.o[j]) if leg else k
    body, rng = S.c[d] - S.o[d], S.h[d] - S.l[d]
    atr_d = S.atr[d] or atr_s
    displacement = body >= st.displacement_atr * atr_d and rng > 0 and body / rng >= 0.5
    bos = S.c[k] - choch_level >= st.bos_margin_atr * (S.atr[k] or atr_s)
    chk["displacement"], chk["bos"] = displacement, bos
    comp["bos_displacement"] = 15 if (displacement and bos) else 8 if (displacement or bos) else 0

    # --- C. volume on displacement
    vs = S.vol_sma[d - 1] if d >= 1 else None
    ratio = (S.v[d] / vs) if vs else 0.0
    chk["volume"] = ratio >= st.volume_multiplier
    comp["volume"] = 10 if ratio >= st.volume_multiplier else 5 if ratio >= 1 + (st.volume_multiplier - 1) / 2 else 0
    r.htf["volume_ratio"] = round(ratio, 2)

    # --- H. zones: FVG, broken structure, order block
    atr_k = S.atr[k] or atr_s
    zones: list[tuple[str, float, float]] = []
    for j in range(min(k + 1, eS), s + 1, -1):
        if j - 2 < s:
            break
        gap_lo, gap_hi = S.h[j - 2], S.l[j]
        if gap_hi - gap_lo >= st.fvg_min_atr * atr_k and S.c[j - 1] > S.o[j - 1]:
            zones.append(("FVG", gap_lo, gap_hi))
            break
    zw = st.level_zone_atr * atr_k
    zones.append(("STRUCTURE", choch_level - zw, choch_level + zw))
    obs = [j for j in range(s, d) if S.c[j] < S.o[j]]
    if obs:
        ob = obs[-1]
        zones.append(("ORDER_BLOCK", S.l[ob], max(S.o[ob], S.c[ob])))
    zones = [z for z in zones if z[2] > extreme]
    zones.sort(key=lambda z: z[2], reverse=True)  # highest first: first one price retraces into
    chk["fvg"] = any(z[0] == "FVG" for z in zones)

    # --- I/J. retest + confirmation
    after = S.close_time(k)
    touched: tuple[str, float, float] | None = None
    confirm_ok = False
    confirm_time = None
    if E is not None and eE >= 2 and E.ts[eE] >= after:
        q0 = next((q for q in range(eE, -1, -1) if E.ts[q] < after), -1) + 1
        for q in range(q0, eE + 1):
            if touched is None:
                for z in zones:
                    if E.l[q] <= z[2]:
                        touched = z
                        break
            if touched and q >= eE - st.confirm_fresh_bars + 1 and q >= 1:
                zl, zh = touched[1], touched[2]
                touch_recent = any(E.l[qq] <= zh for qq in range(max(q0, q - 3), q + 1))
                if (touch_recent and E.c[q] > E.o[q] and E.c[q] > E.h[q - 1] and E.c[q] >= zl
                        and E.l[q] > extreme):
                    confirm_ok, confirm_time = True, E.ts[q]
    else:
        for j in range(k + 1, eS + 1):
            if touched is None:
                for z in zones:
                    if S.l[j] <= z[2]:
                        touched = z
                        break
            if touched and j == eS and S.c[j] > S.o[j] and S.c[j] >= touched[1]:
                confirm_ok, confirm_time = True, S.ts[j]
    if touched is None and eS - k > st.max_bars_to_retest:
        return None  # moved away without retest: setup expired

    zone = touched or (zones[0] if zones else ("STRUCTURE", choch_level - zw, choch_level + zw))
    r.zone_type, r.zone_low, r.zone_high = zone
    chk["retest"] = touched is not None
    chk["retest_confirmed"] = confirm_ok
    if confirm_ok:
        comp["retest_fvg"] = 10 if zone[0] in ("FVG", "ORDER_BLOCK") else 7
        r.confirm_time = confirm_time

    # --- entry / stop / targets
    atr_now = S.atr[eS]
    ref = lp if lp is not None else (E.c[eE] if E is not None and eE >= 0 else S.c[eS])
    if ref > r.zone_high:
        entry, r.entry_mode = r.zone_high, "LIMIT"
    else:
        entry, r.entry_mode = ref, "MARKET"
    sl = extreme - st.sl_buffer_atr * atr_now
    r.entry, r.stop_loss, r.atr = entry, sl, atr_now
    risk = entry - sl
    r.components, r.checks = comp, chk
    r.score = sum(comp.values())
    r.grade = grade_for(r.score)

    def reject(msg: str) -> SetupResult:
        r.stage, r.reject_reason = "REJECTED", msg
        return r

    if risk <= 0 or ref <= extreme:
        return reject("price is at/through the invalidation level")
    levels_s = _unswept_levels(S, eS, entry + st.tp_min_distance_r * risk)
    levels_t = _unswept_levels(T, eT, entry + st.tp_min_distance_r * risk)
    levels_m = _unswept_levels(M, eM, entry + st.tp_min_distance_r * risk)
    tps: list[float] = []
    srcs: list[str] = []
    for lvls, src in ((levels_s, f"{S.bar} internal liquidity"), (levels_t, f"{T.bar} liquidity"), (levels_m, f"{M.bar} liquidity")):
        if lvls:
            tps.append(lvls[0]); srcs.append(src)
            break
    gap = 0.5 * risk
    if tps:
        nxt = [x for x in sorted(set(levels_s + levels_t)) if x >= tps[0] + gap]
        if nxt:
            tps.append(nxt[0]); srcs.append("next swing liquidity")
        nxt3 = [x for x in levels_m if x >= (tps[-1] + gap)] or [x for x in levels_t if x >= tps[-1] + gap]
        if nxt3:
            tps.append(nxt3[0]); srcs.append(f"{M.bar} liquidity")
        while len(tps) < 3:
            last_r = (tps[-1] - entry) / risk
            tps.append(entry + (int(last_r) + 1) * risk); srcs.append("R-multiple projection (no further liquidity)")
    r.tps, r.tp_sources = tps, srcs
    r.rrs = [round((tp - entry) / risk, 2) for tp in tps]

    if not chk["retest_confirmed"]:
        r.stage = "DEVELOPING"
        r.notes.append("structure broken, waiting for retest confirmation" if touched is None
                       else f"retest of {zone[0]} in progress, waiting for {E.bar if E else S.bar} confirmation")
        return r

    # --- K. volatility + hard filters (score can never override these)
    if r.atr_pct is not None and r.atr_pct > st.max_atr_pct:
        return reject(f"volatility too high (ATR {r.atr_pct:.2f}% > {st.max_atr_pct}%)")
    if ref > r.zone_high + st.max_entry_distance_atr * atr_now:
        return reject("price moved too far from the retest zone (missed optimal entry)")
    if risk / atr_now > st.max_sl_atr or risk / abs(entry) * 100 > st.max_sl_pct:
        return reject(f"stop loss too wide ({risk / atr_now:.1f} ATR, {risk / abs(entry) * 100:.2f}%)")
    if not tps:
        return reject("no liquidity target found beyond entry")
    if r.rrs[0] < rk.min_rr:
        return reject(f"R:R to TP1 {r.rrs[0]:.2f} below minimum {rk.min_rr}")
    if r.score < cfg.strategy.min_score:
        return reject(f"score {r.score} below minimum {cfg.strategy.min_score}")
    r.stage = "SIGNAL"
    return r


def _score_htf(r: SetupResult, comp: dict, T: Series, M: Series, eT: int, eM: int) -> None:
    t_ok = (T.ema_fast[eT] is not None and eT >= 3 and T.ema_fast[eT - 3] is not None
            and T.c[eT] > T.ema_fast[eT] and T.ema_fast[eT] > T.ema_fast[eT - 3])
    m_ok = M.ema_slow[eM] is not None and M.c[eM] > M.ema_slow[eM]
    m_against = (M.ema_slow[eM] is not None and M.ema_fast[eM] is not None
                 and M.c[eM] < M.ema_slow[eM] and M.ema_fast[eM] < M.ema_slow[eM])
    comp["htf_alignment"] = (10 if t_ok else 0) + (5 if m_ok else 0)
    r.countertrend = m_against and not t_ok
    r.htf.update({"trend_tf_aligned": t_ok, "major_tf_aligned": m_ok, "countertrend": r.countertrend})


def _score_trend_filters(r: SetupResult, comp: dict, chk: dict, S: Series, eS: int, cfg: BotSettings) -> None:
    ef = S.ema_fast
    ema_ok = ef[eS] is not None and ef[eS - 1] is not None and S.c[eS] > ef[eS] and ef[eS] >= ef[eS - 1]
    chk["ema"] = ema_ok
    comp["ema"] = 5 if ema_ok else 0
    atr_now = S.atr[eS]
    r.atr_pct = atr_now / abs(S.c[eS]) * 100 if atr_now else None
    ok = r.atr_pct is not None and cfg.strategy.min_atr_pct <= r.atr_pct <= cfg.strategy.max_atr_pct
    chk["atr_ok"] = ok
    comp["atr"] = 5 if ok else 0
