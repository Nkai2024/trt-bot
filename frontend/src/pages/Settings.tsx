import { useEffect, useState } from "react";
import { api, usePoll } from "../api";
import type { Live } from "../App";
import { Card, ErrorBox, Field, fmtBig } from "../components/ui";

type S = {
  timeframes: Record<"major" | "trend" | "setup" | "entry", string>;
  strategy: Record<string, number | boolean>;
  risk: Record<string, number | string>;
  scanner: { watchlist: string[] } & Record<string, number | boolean | string[]>;
};
type SettingsResp = { settings: S; defaults: S; bars: string[]; leverage_warning: string };
type Tg = { configured: boolean; bot_token: string; chat_id: string; last_error: string | null };
type Inst = { inst_id: string; volume_usd_24h: number; state: string };

const STRATEGY_FIELDS: [string, string, string?][] = [
  ["min_score", "Minimum signal score", "75 = A setup. Never below 60."],
  ["rsi_period", "RSI period"],
  ["rsi_divergence_min", "RSI divergence min (points)"],
  ["ema_fast", "EMA fast"],
  ["ema_slow", "EMA slow"],
  ["atr_period", "ATR period"],
  ["volume_multiplier", "Volume threshold (× average)"],
  ["volume_sma", "Volume average length"],
  ["displacement_atr", "Displacement body (× ATR)"],
  ["swing_length", "Swing pivot length (bars)"],
  ["sweep_lookback", "Sweep lookback (bars)"],
  ["max_bars_to_choch", "Max bars sweep → CHoCH"],
  ["max_bars_to_retest", "Max bars CHoCH → retest"],
  ["sl_buffer_atr", "Stop buffer (× ATR)"],
  ["max_sl_atr", "Max stop width (× ATR)"],
  ["max_sl_pct", "Max stop width (%)"],
  ["max_entry_distance_atr", "Max distance from zone (× ATR)"],
  ["min_atr_pct", "Min ATR % of price"],
  ["max_atr_pct", "Max ATR % of price"],
  ["signal_expiry_bars", "Limit entry expiry (setup bars)"],
  ["max_hold_hours", "Max holding time (hours)"],
];
const RISK_FIELDS: [string, string, string?][] = [
  ["risk_pct", "Risk per trade (%)", "Default 0.5%"],
  ["max_risk_pct", "Maximum risk per trade (%)"],
  ["daily_max_loss_pct", "Daily loss limit (%)", "Kill switch: no new signals for the rest of the UTC day"],
  ["max_trades_per_day", "Max trades per day"],
  ["max_consecutive_losses", "Max consecutive losses"],
  ["min_rr", "Minimum R:R"],
  ["leverage", "Leverage (×)", "1–200. Does not change risk; only margin and liquidation distance."],
  ["taker_fee_pct", "Taker fee (%)"],
  ["slippage_pct", "Slippage (%)"],
];
const SCANNER_FIELDS: [string, string, string?][] = [
  ["auto_select_top", "Auto-add top N liquid perps", "0 = watchlist only"],
  ["scan_interval_sec", "Scan interval (s)"],
  ["min_volume_usd_24h", "Min 24h volume (USD)"],
  ["max_spread_pct", "Max spread (%)"],
  ["max_24h_range_pct", "Max 24h range (%)"],
  ["min_listing_days", "Min days since listing"],
  ["max_abs_funding_pct", "Max |funding| (%)"],
];

export default function Settings({ live }: { live: Live }) {
  const { data, reload } = usePoll<SettingsResp>("/api/settings", 0);
  const [s, setS] = useState<S | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [newInst, setNewInst] = useState("");
  const insts = usePoll<Inst[]>("/api/instruments", 0);

  useEffect(() => {
    if (data) setS(structuredClone(data.settings));
  }, [data]);

  if (!s || !data) return <Card><p className="text-sm text-slate-500">Loading settings…</p></Card>;

  const dirty = JSON.stringify(s) !== JSON.stringify(data.settings);
  const setSec = <K extends keyof S>(sec: K, k: string, v: unknown) => setS({ ...s, [sec]: { ...s[sec], [k]: v } });
  const num = (sec: "strategy" | "risk" | "scanner", [k, label, hint]: [string, string, string?]) => (
    <Field key={k} label={label} hint={hint}>
      <input
        className="input font-mono"
        type="number"
        step="any"
        value={String(s[sec][k] ?? "")}
        onChange={(e) => setSec(sec, k, e.target.value === "" ? "" : Number(e.target.value))}
      />
    </Field>
  );

  const save = async () => {
    setErr(null);
    setMsg(null);
    try {
      await api("/api/settings", { method: "PUT", body: s });
      setMsg("Settings saved. The scanner is re-running with the new settings.");
      reload();
      live.refreshStatus();
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const reset = async () => {
    if (!confirm("Reset all strategy, risk and scanner settings to defaults? (Account balance is kept.)")) return;
    await api("/api/settings/reset", { method: "POST" });
    reload();
  };
  const addInst = () => {
    const v = newInst.trim().toUpperCase();
    if (!v) return;
    const id = v.endsWith("-USDT-SWAP") ? v : `${v}-USDT-SWAP`;
    if (!s.scanner.watchlist.includes(id)) setSec("scanner", "watchlist", [...s.scanner.watchlist, id]);
    setNewInst("");
  };
  const lev = Number(s.risk.leverage);

  return (
    <div className="space-y-4">
      <div className="sticky top-[7.5rem] z-10 flex flex-wrap items-center gap-2 rounded-xl border border-ink-700 bg-ink-900/95 p-3 backdrop-blur md:top-28">
        <button className="btn-primary" onClick={save} disabled={!dirty}>Save settings</button>
        <button className="btn-ghost" onClick={() => setS(structuredClone(data.settings))} disabled={!dirty}>Discard changes</button>
        <button className="btn-ghost" onClick={reset}>Reset to defaults</button>
        {dirty && <span className="text-xs text-amber-300">Unsaved changes</span>}
        {msg && <span className="text-xs text-long">{msg}</span>}
      </div>
      <ErrorBox error={err} />

      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Watchlist">
          <div className="mb-3 flex flex-wrap gap-2">
            {s.scanner.watchlist.map((i) => (
              <span key={i} className="flex items-center gap-1 rounded-lg border border-ink-600 bg-ink-850 px-2 py-1 text-sm">
                {i}
                <button
                  className="text-slate-500 hover:text-short"
                  aria-label={`Remove ${i}`}
                  onClick={() => setSec("scanner", "watchlist", s.scanner.watchlist.filter((x) => x !== i))}
                >
                  ×
                </button>
              </span>
            ))}
          </div>
          <div className="flex gap-2">
            <input className="input" list="okx-insts" placeholder="Add e.g. ADA or ADA-USDT-SWAP" value={newInst} onChange={(e) => setNewInst(e.target.value)} onKeyDown={(e) => e.key === "Enter" && addInst()} />
            <datalist id="okx-insts">
              {insts.data?.map((i) => <option key={i.inst_id} value={i.inst_id}>{fmtBig(i.volume_usd_24h)}</option>)}
            </datalist>
            <button className="btn-ghost" onClick={addInst}>Add</button>
          </div>
          <p className="mt-2 text-xs text-slate-500">Only active OKX USDT-margined perpetual swaps are accepted. Remember to Save.</p>
        </Card>

        <Card title="Timeframes">
          <div className="grid grid-cols-2 gap-3">
            {(["major", "trend", "setup", "entry"] as const).map((k) => (
              <Field key={k} label={{ major: "Major trend & liquidity", trend: "Trend alignment", setup: "Setup / structure", entry: "Entry confirmation" }[k]}>
                <select className="input" value={s.timeframes[k]} onChange={(e) => setSec("timeframes", k, e.target.value)}>
                  {data.bars.map((b) => <option key={b}>{b}</option>)}
                </select>
              </Field>
            ))}
          </div>
          <p className="mt-2 text-xs text-slate-500">Must be ordered entry ≤ setup ≤ trend ≤ major.</p>
          <div className="mt-4 space-y-2 border-t border-ink-700 pt-3">
            <Toggle label="Send new signals" checked={!!s.scanner.signals_enabled} onChange={(v) => setSec("scanner", "signals_enabled", v)} />
            <Toggle label="Paper trade every signal" checked={!!s.scanner.paper_trading} onChange={(v) => setSec("scanner", "paper_trading", v)} />
            <Toggle label="Move stop to break-even after TP1" checked={!!s.strategy.move_sl_to_be_after_tp1} onChange={(v) => setSec("strategy", "move_sl_to_be_after_tp1", v)} />
          </div>
        </Card>

        <Card title="Risk management">
          <div className="grid grid-cols-2 gap-3">{RISK_FIELDS.map((f) => num("risk", f))}</div>
          {lev >= 50 && <div className="mt-3 rounded-lg border border-short/50 bg-short/10 p-2 text-xs text-short">⚠ {data.leverage_warning}</div>}
          <p className="mt-2 text-xs text-slate-500">Isolated margin recommended. Position size always comes from the stop distance; never increase size after a loss.</p>
        </Card>

        <Card title="Scanner filters">
          <div className="grid grid-cols-2 gap-3">{SCANNER_FIELDS.map((f) => num("scanner", f))}</div>
        </Card>

        <Card title="Strategy" className="lg:col-span-2">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">{STRATEGY_FIELDS.map((f) => num("strategy", f))}</div>
        </Card>

        <TelegramCard onChange={live.refreshStatus} />
        <MaintenanceCard />
      </div>
    </div>
  );
}

function Toggle({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="flex cursor-pointer items-center justify-between gap-3 text-sm">
      <span>{label}</span>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        onClick={() => onChange(!checked)}
        className={`relative h-5 w-9 rounded-full transition-colors ${checked ? "bg-accent" : "bg-ink-600"}`}
      >
        <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${checked ? "left-[1.125rem]" : "left-0.5"}`} />
      </button>
    </label>
  );
}

function TelegramCard({ onChange }: { onChange: () => void }) {
  const { data, reload } = usePoll<Tg>("/api/telegram", 0);
  const [token, setToken] = useState("");
  const [chat, setChat] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [chats, setChats] = useState<{ id: string; type: string; name: string }[] | null>(null);
  const detect = async () => {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const r = await api<{ bot: string; chats: { id: string; type: string; name: string }[] }>("/api/telegram/detect-chat", {
        method: "POST",
        body: { bot_token: token },
      });
      setChats(r.chats);
      if (r.chats.length === 0) setErr(`Token is valid (@${r.bot}), but no messages found. Open @${r.bot} in Telegram, press Start or send "hi", then click Detect again.`);
      else {
        setChat(r.chats[r.chats.length - 1].id);
        setMsg(`Found ${r.chats.length === 1 ? `chat "${r.chats[0].name}"` : `${r.chats.length} chats`} for @${r.bot}. Now click Save & verify.`);
      }
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const run =async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      await fn();
      setMsg(ok);
      reload();
      onChange();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card title="Telegram alerts">
      <div className="mb-3 text-sm">
        Status:{" "}
        {data?.configured ? (
          <span className="text-long">connected · token {data.bot_token} · chat {data.chat_id}</span>
        ) : (
          <span className="text-amber-300">not connected</span>
        )}
        {data?.last_error && <div className="text-xs text-short">Last error: {data.last_error}</div>}
      </div>
      <div className="space-y-3">
        <Field label="Bot token" hint="From @BotFather. Stored encrypted on the server; never shown again.">
          <input className="input font-mono" type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} placeholder="123456:ABC…" />
        </Field>
        <Field label="Chat ID" hint="Send any message to your bot in Telegram first, then press Detect.">
          <div className="flex gap-2">
            <input className="input font-mono" value={chat} onChange={(e) => setChat(e.target.value)} placeholder="e.g. 123456789" />
            <button type="button" className="btn-ghost shrink-0" disabled={busy || !token} onClick={detect}>
              Detect chat ID
            </button>
          </div>
        </Field>
        {chats && chats.length > 1 && (
          <div className="space-y-1 rounded-lg border border-ink-600 p-2 text-sm">
            <div className="text-xs text-slate-400">Several chats found — pick yours:</div>
            {chats.map((c) => (
              <button key={c.id} type="button" className={`block w-full rounded px-2 py-1 text-left hover:bg-ink-800 ${chat === c.id ? "text-accent" : ""}`} onClick={() => setChat(c.id)}>
                {c.name || "(no name)"} · {c.type} · <span className="font-mono">{c.id}</span>
              </button>
            ))}
          </div>
        )}
        <div className="flex flex-wrap gap-2">
          <button
            className="btn-primary"
            disabled={busy || !token || !chat}
            onClick={() => run(() => api("/api/telegram", { method: "PUT", body: { bot_token: token, chat_id: chat } }).then(() => { setToken(""); setChat(""); }), "Connected — a confirmation message was sent.")}
          >
            Save & verify
          </button>
          <button className="btn-ghost" disabled={busy || !data?.configured} onClick={() => run(() => api("/api/telegram/test", { method: "POST" }), "Test message sent.")}>
            Send test
          </button>
          <button
            className="btn-danger"
            disabled={busy || !data?.configured}
            onClick={() => confirm("Remove the stored Telegram credentials?") && run(() => api("/api/telegram", { method: "DELETE" }), "Disconnected.")}
          >
            Disconnect
          </button>
        </div>
        <ErrorBox error={err} />
        {msg && <div className="text-sm text-long">{msg}</div>}
      </div>
    </Card>
  );
}

function MaintenanceCard() {
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const backup = async () => {
    setErr(null);
    setMsg(null);
    try {
      const r = await api<{ file: string }>("/api/backup", { method: "POST" });
      setMsg(`Backup written to ${r.file}`);
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const exportJson = async () => {
    const data = await api("/api/export");
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `trt-export-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };
  return (
    <Card title="Data & backup">
      <div className="flex flex-wrap gap-2">
        <button className="btn-ghost" onClick={backup}>Back up database</button>
        <button className="btn-ghost" onClick={() => exportJson().catch((e) => setErr(e.message))}>Export JSON</button>
      </div>
      <p className="mt-2 text-xs text-slate-500">SQLite: snapshot into data/backups. PostgreSQL (Docker): run scripts/backup.sh — see README.</p>
      {msg && <div className="mt-2 text-sm text-long">{msg}</div>}
      <div className="mt-2"><ErrorBox error={err} /></div>
      <div className="mt-3 rounded-lg border border-ink-700 p-2 text-xs text-slate-400">
        Live order execution is not part of this release. No exchange API keys are requested or stored.
      </div>
    </Card>
  );
}
