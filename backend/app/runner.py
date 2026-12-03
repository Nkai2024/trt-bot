"""One-shot scan for scheduled environments (GitHub Actions cron).

Runs one market scan + one tracker pass, sends Telegram alerts, then exits.
State (signals, dedup keys, paper trades) lives in DATA_DIR/trt.db, which the
workflow persists between runs with actions/cache.

Settings come from the repo file `trt_settings.json` (edit it on GitHub to change
watchlist, risk, timeframes...). Telegram credentials come from environment variables
(GitHub encrypted secrets) and are never written to the repository.

Usage:  python -m app.runner
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path

from .db import init_db
from .settings_store import BotSettings, save_settings

log = logging.getLogger("trt.runner")
SETTINGS_FILE = Path(os.environ.get("TRT_SETTINGS_FILE", "../trt_settings.json"))


async def main() -> int:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    init_db()
    if SETTINGS_FILE.exists():
        save_settings(BotSettings.model_validate(json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))))
        log.info("settings loaded from %s", SETTINGS_FILE)

    from . import crypto
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(), os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if tok and chat:
        crypto.set_secret("telegram_token", tok)
        crypto.set_secret("telegram_chat_id", chat)
    else:
        log.warning("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set - no alerts will be sent")

    from .scanner import ScannerService
    sc = ScannerService()
    failed = False
    try:
        await sc.okx.sync_time()
        if os.environ.get("TRT_TEST_MESSAGE", "").lower() in ("1", "true"):
            ok = await sc.telegram.send("✅ TRT BOT GitHub scanner connected.\nScanning OKX every ~5 minutes, even when your PC is off.")
            log.info("test message sent: %s %s", ok, sc.telegram.last_error or "")
        await sc.scan_once()
        await sc.track_once()
        if sc.last_error:
            log.warning("scan finished with errors: %s", sc.last_error)
            failed = sc.last_error.startswith("all instruments failed")
        from .db import session_scope
        from .models import ScannerSnapshot
        with session_scope() as s:
            for row in s.query(ScannerSnapshot).all():
                d = row.data
                log.info("%-16s %-10s score=%-3s %s", d["inst_id"], d.get("status"), d.get("score"),
                         d.get("reject_reason") or d.get("signal_issue") or "; ".join(d.get("filter_reasons") or d.get("notes") or []))
    except Exception as e:  # report and fail the job so GitHub shows a red run
        log.exception("run failed: %s", e)
        failed = True
    finally:
        sc._persist_state()
        await sc.okx.close()
        await sc.telegram.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
