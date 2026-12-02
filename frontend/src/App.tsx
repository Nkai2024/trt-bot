import { useCallback, useEffect, useState } from "react";
import { api, ApiError, setToken, useLiveSocket, type WsMessage } from "./api";
import type { ScannerRow, Status } from "./types";
import { fmtTime } from "./components/ui";
import Overview from "./pages/Overview";
import Scanner from "./pages/Scanner";
import Signals from "./pages/Signals";
import History from "./pages/History";
import RiskCalc from "./pages/RiskCalc";
import Backtest from "./pages/Backtest";
import Analytics from "./pages/Analytics";
import Settings from "./pages/Settings";

const TABS = [
  ["overview", "Overview"],
  ["scanner", "Live Scanner"],
  ["signals", "Active Signals"],
  ["history", "Signal History"],
  ["risk", "Risk Calculator"],
  ["analytics", "Performance"],
  ["backtest", "Backtest"],
  ["settings", "Settings"],
] as const;
type Tab = (typeof TABS)[number][0];

export type Live = { status: Status | null; scanner: ScannerRow[]; version: number; refreshStatus: () => void };

function Login({ onDone }: { onDone: () => void }) {
  const [t, setT] = useState("");
  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <form
        className="card w-full max-w-sm space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          setToken(t);
          onDone();
        }}
      >
        <h1 className="text-lg font-semibold text-accent">TRT BOT</h1>
        <p className="text-sm text-slate-400">This server requires the admin token (ADMIN_TOKEN in .env).</p>
        <input className="input" type="password" value={t} onChange={(e) => setT(e.target.value)} placeholder="Admin token" autoFocus />
        <button className="btn-primary w-full">Unlock</button>
      </form>
    </div>
  );
}

export default function App() {
  const [tab, setTab] = useState<Tab>(() => (location.hash.slice(1) as Tab) || "overview");
  const [status, setStatus] = useState<Status | null>(null);
  const [scanner, setScanner] = useState<ScannerRow[]>([]);
  const [version, setVersion] = useState(0);
  const [needLogin, setNeedLogin] = useState(false);
  const [authNonce, setAuthNonce] = useState(0);
  const [menuOpen, setMenuOpen] = useState(false);

  const refreshStatus = useCallback(async () => {
    try {
      setStatus(await api<Status>("/api/status"));
      setNeedLogin(false);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setNeedLogin(true);
    }
  }, []);

  useEffect(() => {
    refreshStatus();
    api<ScannerRow[]>("/api/scanner").then(setScanner).catch(() => undefined);
    const id = setInterval(refreshStatus, 15000);
    return () => clearInterval(id);
  }, [refreshStatus, authNonce]);

  useEffect(() => {
    if (location.hash.slice(1) !== tab) location.hash = tab;
  }, [tab]);
  useEffect(() => {
    // follow back/forward and hand-edited URLs
    const onHash = () => {
      const h = location.hash.slice(1);
      if (TABS.some(([k]) => k === h)) setTab(h as Tab);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const connected = useLiveSocket((m: WsMessage) => {
    if (m.type === "scanner") setScanner(m.data as ScannerRow[]);
    else if (m.type === "status") setStatus((s) => ({ ...(s ?? {}), ...(m.data as Status) }));
    else if (m.type === "signal" || m.type === "signal_update") {
      setVersion((v) => v + 1);
      refreshStatus();
    }
  });

  if (needLogin) return <Login onDone={() => setAuthNonce((n) => n + 1)} />;

  const live: Live = { status, scanner, version, refreshStatus };
  const online = status?.online;
  const age = status?.last_update_age_sec;

  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-20 border-b border-ink-700 bg-ink-950/90 backdrop-blur">
        <div className="mx-auto flex max-w-7xl items-center gap-3 px-4 py-3">
          <div className="flex items-baseline gap-2">
            <span className="text-lg font-bold tracking-tight text-accent">⚡ TRT BOT</span>
            <span className="hidden text-xs text-slate-500 sm:inline">True Reversal Trader · signals only</span>
          </div>
          <div className="ml-auto flex items-center gap-3 text-xs">
            <span className="flex items-center gap-1.5" title={status?.last_error ?? ""}>
              <span className={`h-2 w-2 rounded-full ${online ? "bg-long" : "bg-short"} ${online ? "" : "animate-pulse"}`} />
              <span className="text-slate-300">{online ? "Scanner online" : "Scanner offline"}</span>
            </span>
            <span className="hidden text-slate-500 md:inline">
              Last market update: {status?.last_success ? `${fmtTime(status.last_success)} (${Math.round(age ?? 0)}s ago)` : "—"}
            </span>
            <span className={`hidden sm:inline ${connected ? "text-slate-500" : "text-amber-400"}`}>{connected ? "live" : "reconnecting…"}</span>
            <button className="btn-ghost md:hidden" onClick={() => setMenuOpen((o) => !o)} aria-label="Menu">☰</button>
          </div>
        </div>
        <nav className={`mx-auto max-w-7xl px-2 pb-2 ${menuOpen ? "block" : "hidden"} md:block`}>
          <div className="flex flex-col gap-1 md:flex-row md:flex-wrap">
            {TABS.map(([k, label]) => (
              <button
                key={k}
                onClick={() => {
                  setTab(k);
                  setMenuOpen(false);
                }}
                className={`rounded-lg px-3 py-1.5 text-left text-sm transition-colors ${tab === k ? "bg-accent/15 text-accent" : "text-slate-400 hover:text-slate-200"}`}
              >
                {label}
              </button>
            ))}
          </div>
        </nav>
        {(status?.paused || status?.risk?.blocked || !status?.signals_enabled) && status && (
          <div className="border-t border-amber-400/30 bg-amber-400/10 px-4 py-1.5 text-center text-xs text-amber-200">
            {status.paused && "Scanner paused — no new signals. "}
            {!status.signals_enabled && "Signals disabled in settings. "}
            {status.risk?.kill_switch && "DAILY KILL SWITCH ACTIVE — daily loss limit reached, no new signals until 00:00 UTC. "}
            {status.risk?.blocked && !status.risk.kill_switch && `New signals blocked: ${status.risk.block_reasons.join("; ")}`}
          </div>
        )}
      </header>
      <main className="mx-auto max-w-7xl p-4">
        {tab === "overview" && <Overview live={live} />}
        {tab === "scanner" && <Scanner live={live} />}
        {tab === "signals" && <Signals live={live} />}
        {tab === "history" && <History live={live} />}
        {tab === "risk" && <RiskCalc />}
        {tab === "analytics" && <Analytics live={live} />}
        {tab === "backtest" && <Backtest />}
        {tab === "settings" && <Settings live={live} />}
      </main>
      <footer className="mx-auto max-w-7xl px-4 pb-6 text-xs text-slate-600">
        Signals only — TRT BOT never places orders. Market data: OKX public API V5. Not financial advice.
      </footer>
    </div>
  );
}
