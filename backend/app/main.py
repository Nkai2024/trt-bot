"""TRT BOT — FastAPI application (REST + WebSocket). Signals only: no order execution exists in this codebase."""
from __future__ import annotations

import asyncio
import hmac

import httpx
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select, text

from . import crypto
from .analytics import MIN_MEANINGFUL_TRADES, report
from .backtest import run_backtest
from .config import get_env
from .db import init_db, session_scope
from .models import BacktestRun, PaperTrade, ScannerSnapshot, Signal, SignalEvent, utcnow
from .okx import OKXError
from .risk import LEVERAGE_WARNING, daily_state, position_size, today_utc
from .scanner import ScannerService
from .settings_store import BAR_MS, BotSettings, get_settings, save_settings
from .ws import hub

env = get_env()
log_dir = env.data_path / "logs"
log_dir.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=env.log_level.upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[logging.StreamHandler(), RotatingFileHandler(log_dir / "trt.log", maxBytes=5_000_000, backupCount=5)],
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("trt")

scanner: ScannerService | None = None
backtest_tasks: dict[int, asyncio.Task] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    global scanner
    init_db()
    get_settings()
    if env.telegram_bot_token and env.telegram_chat_id and not crypto.get_secret("telegram_token"):
        crypto.set_secret("telegram_token", env.telegram_bot_token)
        crypto.set_secret("telegram_chat_id", env.telegram_chat_id)
    # Backtests interrupted by a restart cannot resume.
    with session_scope() as s:
        for r in s.scalars(select(BacktestRun).where(BacktestRun.status == "RUNNING")).all():
            r.status, r.error = "FAILED", "interrupted by restart"
    scanner = ScannerService()
    await scanner.start()
    log.info("TRT BOT started")
    yield
    log.info("TRT BOT shutting down")
    for t in backtest_tasks.values():
        t.cancel()
    await scanner.stop()


app = FastAPI(title="TRT BOT — True Reversal Trader", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in env.cors_origins.split(",") if o.strip()],
                   allow_methods=["*"], allow_headers=["*"])


def require_auth(request: Request) -> None:
    if not env.admin_token:
        return
    h = request.headers.get("authorization", "")
    tok = h[7:] if h.lower().startswith("bearer ") else ""
    if not hmac.compare_digest(tok, env.admin_token):
        raise HTTPException(401, "invalid or missing admin token")


api = Depends(require_auth)


def _sc() -> ScannerService:
    if scanner is None:
        raise HTTPException(503, "scanner not started")
    return scanner


def iso(dt: datetime | None) -> str | None:
    """SQLite returns naive datetimes; every timestamp in this app is UTC."""
    if dt is None:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat()


def sig_dict(s: Signal, with_events: bool = False, events: list | None = None) -> dict:
    d = {c.name: getattr(s, c.name) for c in Signal.__table__.columns}
    d.pop("trade_state", None)
    for k in ("created_at", "expires_at", "filled_at", "closed_at"):
        if d.get(k):
            d[k] = iso(d[k])
    if s.last_price and s.status != "CLOSED":
        ref = s.fill_price or s.entry_price
        d["distance_from_entry_pct"] = round((s.last_price / ref - 1) * 100, 3)
        risk = abs(ref - s.stop_loss)
        sign = 1 if s.direction == "LONG" else -1
        d["open_r"] = round(sign * (s.last_price - ref) / risk, 2) if s.fill_price and risk else None
    if with_events:
        d["events"] = [{"type": e.type, "price": e.price, "message": e.message, "at": iso(e.created_at)}
                       for e in events or []]
    return d


# ---------------------------------------------------------------- health / status
@app.get("/api/health")
def health():
    db_ok = True
    try:
        with session_scope() as s:
            s.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    st = scanner.status() if scanner else {"online": False}
    ok = db_ok and st.get("online", False)
    return JSONResponse({"ok": ok, "db": db_ok, "scanner_online": st.get("online"),
                         "last_success": st.get("last_success")}, status_code=200 if ok else 503)


@app.get("/api/status", dependencies=[api])
def status():
    cfg = get_settings()
    return {**_sc().status(), "risk": daily_state(cfg.risk), "server_time": datetime.now(timezone.utc).isoformat(),
            "live_trading": False}


@app.post("/api/scanner/pause", dependencies=[api])
def pause():
    _sc().set_paused(True)
    return _sc().status()


@app.post("/api/scanner/resume", dependencies=[api])
def resume():
    _sc().set_paused(False)
    return _sc().status()


@app.post("/api/scanner/scan-now", dependencies=[api])
def scan_now():
    _sc().scan_now.set()
    return {"ok": True}


@app.get("/api/scanner", dependencies=[api])
def scanner_rows():
    with session_scope() as s:
        rows = s.scalars(select(ScannerSnapshot)).all()
        out = [r.data for r in rows]
    order = {inst: i for i, inst in enumerate(_sc().universe)}
    return sorted(out, key=lambda d: order.get(d["inst_id"], 999))


@app.get("/api/instruments", dependencies=[api])
async def instruments():
    sc = _sc()
    try:
        await sc.refresh_instruments()
    except OKXError as e:
        raise HTTPException(502, f"OKX unavailable: {e}")
    out = []
    for inst, meta in sc.instruments.items():
        t = sc.tickers.get(inst, {})
        try:
            vol = float(t.get("volCcy24h") or 0) * float(t.get("last") or 0)
        except ValueError:
            vol = 0
        out.append({"inst_id": inst, "state": meta.get("state"), "volume_usd_24h": vol,
                    "list_time": meta.get("listTime"), "max_leverage": meta.get("lever")})
    return sorted(out, key=lambda x: -x["volume_usd_24h"])


# ---------------------------------------------------------------- settings
@app.get("/api/settings", dependencies=[api])
def read_settings():
    return {"settings": get_settings().model_dump(), "defaults": BotSettings().model_dump(),
            "bars": list(BAR_MS), "leverage_warning": LEVERAGE_WARNING}


@app.put("/api/settings", dependencies=[api])
async def write_settings(body: dict):
    try:
        new = BotSettings.model_validate(body)
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False))
    sc = _sc()
    unknown = []
    if sc.instruments:
        unknown = [i for i in new.scanner.watchlist if i not in sc.instruments]
    if unknown:
        raise HTTPException(422, f"not active OKX USDT perpetuals: {', '.join(unknown)}")
    old = get_settings()
    saved = save_settings(new)
    if old.timeframes != saved.timeframes or old.strategy != saved.strategy:
        sc.candles.clear()
    sc.scan_now.set()
    return {"settings": saved.model_dump()}


@app.post("/api/settings/reset", dependencies=[api])
def reset_settings():
    cur = get_settings()
    new = BotSettings()
    new.risk.account_balance = cur.risk.account_balance
    return {"settings": save_settings(new).model_dump()}


# ---------------------------------------------------------------- telegram
class TelegramIn(BaseModel):
    bot_token: str = Field(min_length=20, max_length=100)
    chat_id: str = Field(min_length=1, max_length=40)


@app.get("/api/telegram", dependencies=[api])
def telegram_get():
    tok, chat = _sc().telegram.credentials()
    return {"configured": bool(tok and chat), "bot_token": crypto.mask(tok, 4), "chat_id": crypto.mask(chat, 3),
            "last_error": _sc().telegram.last_error}


@app.put("/api/telegram", dependencies=[api])
async def telegram_put(body: TelegramIn):
    ok = await _sc().telegram.send("✅ TRT BOT connected. You will receive signals here.", body.bot_token.strip(),
                                   body.chat_id.strip())
    if not ok:
        raise HTTPException(400, f"Telegram rejected the credentials: {_sc().telegram.last_error}")
    crypto.set_secret("telegram_token", body.bot_token.strip())
    crypto.set_secret("telegram_chat_id", body.chat_id.strip())
    return telegram_get()


class TokenIn(BaseModel):
    bot_token: str = Field(min_length=20, max_length=100)


@app.post("/api/telegram/detect-chat", dependencies=[api])
async def telegram_detect_chat(body: TokenIn):
    """List chats that recently messaged the bot (Telegram getUpdates), so users needn't look up their chat ID."""
    tok = body.bot_token.strip()
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            me = (await c.get(f"https://api.telegram.org/bot{tok}/getMe")).json()
            if not me.get("ok"):
                raise HTTPException(400, f"Telegram rejected the token: {me.get('description', 'invalid token')}")
            upd = (await c.get(f"https://api.telegram.org/bot{tok}/getUpdates", params={"limit": 100})).json()
    except httpx.HTTPError as e:
        raise HTTPException(502, f"could not reach Telegram: {type(e).__name__}")
    if not upd.get("ok"):
        raise HTTPException(400, upd.get("description", "getUpdates failed (is a webhook set on this bot?)"))
    chats: dict[str, dict] = {}
    for u in upd.get("result", []):
        msg = u.get("message") or u.get("channel_post") or u.get("my_chat_member") or u.get("edited_message") or {}
        ch = msg.get("chat")
        if ch:
            name = ch.get("title") or " ".join(x for x in (ch.get("first_name"), ch.get("last_name")) if x) \
                or ch.get("username") or ""
            chats[str(ch["id"])] = {"id": str(ch["id"]), "type": ch.get("type"), "name": name}
    return {"bot": me["result"].get("username"), "chats": list(chats.values())}


@app.post("/api/telegram/test", dependencies=[api])
async def telegram_test():
    if not _sc().telegram.configured():
        raise HTTPException(400, "Telegram is not configured")
    ok = await _sc().telegram.send("🔔 TRT BOT test message — notifications are working.")
    if not ok:
        raise HTTPException(502, f"send failed: {_sc().telegram.last_error}")
    return {"ok": True}


@app.delete("/api/telegram", dependencies=[api])
def telegram_delete():
    crypto.delete_secret("telegram_token")
    crypto.delete_secret("telegram_chat_id")
    return telegram_get()


# ---------------------------------------------------------------- signals
@app.get("/api/signals", dependencies=[api])
def list_signals(status: str = Query("all", pattern="^(all|open|closed)$"), limit: int = Query(200, le=2000)):
    with session_scope() as s:
        q = select(Signal).order_by(Signal.created_at.desc()).limit(limit)
        if status == "open":
            q = q.where(Signal.status != "CLOSED")
        elif status == "closed":
            q = q.where(Signal.status == "CLOSED")
        return [sig_dict(x) for x in s.scalars(q).all()]


@app.get("/api/signals/{sid}", dependencies=[api])
def get_signal(sid: str):
    with session_scope() as s:
        sig = s.get(Signal, sid)
        if not sig:
            raise HTTPException(404, "signal not found")
        ev = s.scalars(select(SignalEvent).where(SignalEvent.signal_id == sid).order_by(SignalEvent.id)).all()
        d = sig_dict(sig, True, ev)
        pt = s.scalar(select(PaperTrade).where(PaperTrade.signal_id == sid))
        d["paper_trade"] = _pt_dict(pt) if pt else None
        return d


# ---------------------------------------------------------------- risk
class RiskCalcIn(BaseModel):
    entry: float = Field(gt=0)
    stop: float = Field(gt=0)
    tps: list[float] = []
    balance: float | None = Field(None, gt=0)
    risk_pct: float | None = Field(None, gt=0)
    leverage: float | None = Field(None, ge=1, le=200)
    inst_id: str | None = None


@app.post("/api/risk/calc", dependencies=[api])
def risk_calc(body: RiskCalcIn):
    cfg = get_settings().risk
    meta = _sc().instruments.get(body.inst_id or "", {})
    try:
        return position_size(
            balance=body.balance or cfg.account_balance, risk_pct=body.risk_pct or cfg.risk_pct,
            entry=body.entry, stop=body.stop, leverage=body.leverage or cfg.leverage, taker_fee_pct=cfg.taker_fee_pct,
            ct_val=float(meta["ctVal"]) if meta.get("ctVal") else None,
            lot_sz=float(meta["lotSz"]) if meta.get("lotSz") else None,
            min_sz=float(meta["minSz"]) if meta.get("minSz") else None,
            tps=body.tps, max_risk_pct=cfg.max_risk_pct)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/risk/state", dependencies=[api])
def risk_state():
    return daily_state(get_settings().risk)


# ---------------------------------------------------------------- paper / analytics
def _pt_dict(p: PaperTrade) -> dict:
    d = {c.name: getattr(p, c.name) for c in PaperTrade.__table__.columns}
    for k in ("opened_at", "closed_at", "created_at"):
        if d.get(k):
            d[k] = iso(d[k])
    return d


@app.get("/api/paper/trades", dependencies=[api])
def paper_trades(limit: int = Query(500, le=5000)):
    with session_scope() as s:
        return [_pt_dict(p) for p in s.scalars(select(PaperTrade).order_by(PaperTrade.created_at.desc()).limit(limit))]


@app.get("/api/analytics", dependencies=[api])
def analytics():
    cfg = get_settings()
    with session_scope() as s:
        closed = s.scalars(select(PaperTrade).where(PaperTrade.status == "CLOSED").order_by(PaperTrade.closed_at)).all()
        trades = [{"r": p.r_multiple or 0, "pnl": p.pnl_usd, "direction": p.direction, "inst_id": p.inst_id,
                   "setup_tf": p.setup_tf, "closed_at": p.closed_at} for p in closed]
    rep = report(trades, cfg.risk.account_balance)
    rep["min_trades"] = MIN_MEANINGFUL_TRADES
    return rep


@app.get("/api/overview", dependencies=[api])
def overview():
    cfg = get_settings()
    start = today_utc()
    with session_scope() as s:
        signals_today = s.scalar(select(func.count(Signal.id)).where(Signal.created_at >= start))
        open_signals = s.scalar(select(func.count(Signal.id)).where(Signal.status != "CLOSED"))
        closed = s.scalars(select(Signal).where(Signal.status == "CLOSED", Signal.result_r.is_not(None))).all()
        rs = [x.result_r for x in closed]
        planned = [x.rr1 for x in s.scalars(select(Signal)).all()]
        pts = s.scalars(select(PaperTrade).where(PaperTrade.status == "CLOSED")).all()
        today_pnl = sum(p.pnl_usd for p in pts if p.closed_at and p.closed_at.replace(tzinfo=p.closed_at.tzinfo or timezone.utc) >= start)
        open_pnl = 0.0
        for p in s.scalars(select(PaperTrade).where(PaperTrade.status == "OPEN")).all():
            sig = s.get(Signal, p.signal_id)
            if sig and sig.last_price and p.entry:
                sign = 1 if p.direction == "LONG" else -1
                open_pnl += sign * (sig.last_price - p.entry) * p.qty
    rep = report([{"r": r, "direction": "", "inst_id": "", "setup_tf": "", "closed_at": "1970-01-01T00:00:00+00:00"}
                  for r in rs])["summary"]
    return {
        "account_balance": cfg.risk.account_balance,
        "paper_equity": round(cfg.risk.account_balance + sum(p.pnl_usd for p in pts), 4),
        "daily_pnl": round(today_pnl, 4),
        "open_pnl": round(open_pnl, 4),
        "signals_today": signals_today,
        "open_signals": open_signals,
        "closed_signals": len(rs),
        "winning_signals": rep["wins"],
        "losing_signals": rep["losses"],
        "win_rate": rep["win_rate"],
        "profit_factor": rep["profit_factor"],
        "total_r": rep["total_r"],
        "avg_planned_rr": round(sum(planned) / len(planned), 2) if planned else None,
        "avg_realized_r": rep["avg_r"],
        "max_drawdown_r": rep["max_drawdown_r"],
        "sample_size_ok": len(rs) >= MIN_MEANINGFUL_TRADES,
        "min_trades": MIN_MEANINGFUL_TRADES,
        "risk": daily_state(cfg.risk),
    }


@app.patch("/api/account", dependencies=[api])
def set_balance(body: dict):
    try:
        bal = float(body.get("account_balance"))
    except (TypeError, ValueError):
        raise HTTPException(422, "account_balance must be a number")
    cfg = get_settings()
    cfg.risk.account_balance = bal
    try:
        return {"settings": save_settings(cfg).model_dump()}
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False))


# ---------------------------------------------------------------- backtest
class BacktestIn(BaseModel):
    instruments: list[str] = Field(min_length=1, max_length=10)
    days: int = Field(30, ge=3, le=180)
    setup_timeframes: list[str] = []
    start_balance: float | None = Field(None, gt=0)
    include_funding: bool = True


@app.post("/api/backtest", dependencies=[api])
async def start_backtest(body: BacktestIn):
    sc = _sc()
    await sc.refresh_instruments()
    bad = [i for i in body.instruments if i not in sc.instruments]
    if bad:
        raise HTTPException(422, f"unknown instruments: {bad}")
    if any(tf not in ("5m", "15m", "30m", "1H") for tf in body.setup_timeframes):
        raise HTTPException(422, "setup timeframes must be among 5m, 15m, 30m, 1H")
    if any(not t.done() for t in backtest_tasks.values()):
        raise HTTPException(409, "a backtest is already running")
    cfg = get_settings()
    params = body.model_dump()
    params["settings"] = cfg.model_dump()
    with session_scope() as s:
        run = BacktestRun(params=params, status="RUNNING", progress="queued")
        s.add(run)
        s.flush()
        rid = run.id
    backtest_tasks[rid] = asyncio.create_task(run_backtest(rid, params, cfg, sc.okx))
    return {"id": rid}


@app.get("/api/backtest", dependencies=[api])
def list_backtests():
    with session_scope() as s:
        runs = s.scalars(select(BacktestRun).order_by(BacktestRun.id.desc()).limit(50)).all()
        return [{"id": r.id, "status": r.status, "progress": r.progress, "error": r.error,
                 "created_at": iso(r.created_at), "params": {k: v for k, v in r.params.items() if k != "settings"},
                 "summary": (r.result or {}).get("summary")} for r in runs]


@app.get("/api/backtest/{rid}", dependencies=[api])
def get_backtest(rid: int):
    with session_scope() as s:
        r = s.get(BacktestRun, rid)
        if not r:
            raise HTTPException(404, "not found")
        return {"id": r.id, "status": r.status, "progress": r.progress, "error": r.error, "params": r.params,
                "result": r.result, "created_at": iso(r.created_at)}


@app.post("/api/backtest/{rid}/cancel", dependencies=[api])
def cancel_backtest(rid: int):
    t = backtest_tasks.get(rid)
    if not t or t.done():
        raise HTTPException(404, "no running backtest with that id")
    t.cancel()
    return {"ok": True}


# ---------------------------------------------------------------- backup / export
@app.get("/api/export", dependencies=[api])
def export_all():
    with session_scope() as s:
        sigs = [sig_dict(x) for x in s.scalars(select(Signal)).all()]
        evs = [{"signal_id": e.signal_id, "type": e.type, "price": e.price, "at": iso(e.created_at)}
               for e in s.scalars(select(SignalEvent)).all()]
        pts = [_pt_dict(p) for p in s.scalars(select(PaperTrade)).all()]
    return JSONResponse({"exported_at": utcnow().isoformat(), "settings": get_settings().model_dump(),
                         "signals": sigs, "signal_events": evs, "paper_trades": pts},
                        headers={"Content-Disposition": "attachment; filename=trt-export.json"})


@app.post("/api/backup", dependencies=[api])
def backup():
    url = env.database_url
    if not url.startswith("sqlite"):
        raise HTTPException(400, "PostgreSQL: use scripts/backup.sh (pg_dump). JSON export: GET /api/export")
    src = Path(url.split("///", 1)[1])
    dst_dir = env.data_path / "backups"
    dst_dir.mkdir(exist_ok=True)
    dst = dst_dir / f"trt-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.db"
    import sqlite3
    with sqlite3.connect(src) as a, sqlite3.connect(dst) as b:
        a.backup(b)
    return {"ok": True, "file": str(dst)}


# ---------------------------------------------------------------- websocket
@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket, token: str = ""):
    if env.admin_token and not hmac.compare_digest(token, env.admin_token):
        await ws.close(code=4401)
        return
    await hub.connect(ws)
    try:
        if scanner:
            await ws.send_json({"type": "status", "data": scanner.status()})
        while True:
            await ws.receive_text()  # keepalive pings from client
    except WebSocketDisconnect:
        pass
    finally:
        await hub.disconnect(ws)


# ---------------------------------------------------------------- frontend (built React app)
_dist = Path(env.frontend_dist)
if _dist.is_dir() and (_dist / "index.html").exists():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = _dist / path
        if path and f.is_file():
            return FileResponse(f)
        return FileResponse(_dist / "index.html")
