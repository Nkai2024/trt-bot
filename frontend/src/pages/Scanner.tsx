import { Fragment, useState } from "react";
import { api } from "../api";
import type { Live } from "../App";
import { Badge, Card, DirBadge, Empty, fmtBig, fmtNum, fmtPrice, fmtTime, ScoreBar } from "../components/ui";

const COMP_LABELS: Record<string, string> = {
  liquidity_sweep: "Liquidity sweep",
  rsi_divergence: "RSI divergence",
  volume: "Volume",
  htf_alignment: "HTF alignment",
  choch: "CHoCH",
  bos_displacement: "BOS / displacement",
  retest_fvg: "Retest / FVG",
  ema: "EMA",
  atr: "ATR",
};
const MAX: Record<string, number> = { liquidity_sweep: 15, rsi_divergence: 10, volume: 10, htf_alignment: 15, choch: 15, bos_displacement: 15, retest_fvg: 10, ema: 5, atr: 5 };

export default function Scanner({ live }: { live: Live }) {
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const rows = live.scanner;
  const st = live.status;

  const act = async (path: string) => {
    setBusy(true);
    try {
      await api(path, { method: "POST" });
      live.refreshStatus();
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card
      title="Live Scanner"
      right={
        <div className="flex items-center gap-2">
          <span className="hidden text-xs text-slate-500 sm:inline">
            {st?.last_scan_duration_sec != null && `scan ${st.last_scan_duration_sec}s · `}#{st?.scan_count ?? 0}
          </span>
          <button className="btn-ghost" disabled={busy} onClick={() => act("/api/scanner/scan-now")}>Scan now</button>
          {st?.paused ? (
            <button className="btn-primary" disabled={busy} onClick={() => act("/api/scanner/resume")}>Resume signals</button>
          ) : (
            <button className="btn-danger" disabled={busy} onClick={() => act("/api/scanner/pause")}>Pause signals</button>
          )}
        </div>
      }
    >
      {rows.length === 0 ? (
        <Empty>Waiting for the first scan…</Empty>
      ) : (
        <div className="-mx-4 overflow-x-auto">
          <table className="w-full">
            <thead className="border-b border-ink-700">
              <tr>
                <th className="th">Instrument</th>
                <th className="th text-right">Price</th>
                <th className="th text-right">24h</th>
                <th className="th text-right">24h Volume</th>
                <th className="th">Trend (1H / 4H)</th>
                <th className="th">Reversal</th>
                <th className="th">Score</th>
                <th className="th">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-ink-800">
              {rows.map((r) => (
                <Fragment key={r.inst_id}>
                  <tr className="cursor-pointer hover:bg-ink-850" onClick={() => setOpen(open === r.inst_id ? null : r.inst_id)}>
                    <td className="td font-medium">{r.inst_id}</td>
                    <td className="td text-right font-mono">{fmtPrice(r.price)}</td>
                    <td className={`td text-right font-mono ${(r.change_24h_pct ?? 0) >= 0 ? "text-long" : "text-short"}`}>
                      {r.change_24h_pct == null ? "—" : `${r.change_24h_pct >= 0 ? "+" : ""}${fmtNum(r.change_24h_pct)}%`}
                    </td>
                    <td className="td text-right font-mono">{fmtBig(r.volume_usd_24h)}</td>
                    <td className="td text-xs">
                      <Trend t={r.trend} /> / <Trend t={r.major_trend} />
                    </td>
                    <td className="td"><DirBadge d={r.direction} /></td>
                    <td className="td"><ScoreBar score={r.score} /></td>
                    <td className="td"><Badge v={r.status} /></td>
                  </tr>
                  {open === r.inst_id && (
                    <tr className="bg-ink-850/60">
                      <td colSpan={8} className="px-4 py-3 text-sm">
                        <Detail r={r} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="mt-3 text-xs text-slate-500">
        Developing setups (SWEEP / DEVELOPING) are not signals. Only completed-candle confirmations become signals. Click a row for details.
      </p>
    </Card>
  );
}

function Trend({ t }: { t?: string }) {
  const c = t === "BULLISH" ? "text-long" : t === "BEARISH" ? "text-short" : "text-slate-400";
  return <span className={c}>{t ?? "—"}</span>;
}

function Detail({ r }: { r: Live["scanner"][number] }) {
  const s = r.setup;
  return (
    <div className="grid gap-4 md:grid-cols-3">
      <div className="space-y-1">
        <div className="label">Market</div>
        <KV k="Spread" v={r.spread_pct == null ? "—" : `${fmtNum(r.spread_pct, 4)}%`} />
        <KV k="Funding" v={r.funding_rate_pct == null ? "—" : `${fmtNum(r.funding_rate_pct, 4)}%`} />
        <KV k="Open interest" v={fmtBig(r.open_interest_usd)} />
        <KV k="Last candle close" v={fmtTime(r.last_candle_close)} />
        <KV k="Updated" v={fmtTime(r.updated_at)} />
        {r.filter_reasons && r.filter_reasons.length > 0 && <div className="pt-1 text-amber-300">Filtered: {r.filter_reasons.join("; ")}</div>}
        {r.notes?.map((n) => <div key={n} className="text-slate-400">{n}</div>)}
        {r.reject_reason && <div className="text-amber-300">Rejected: {r.reject_reason}</div>}
        {r.signal_issue && <div className="text-accent">{r.signal_issue}</div>}
      </div>
      {s ? (
        <>
          <div className="space-y-1">
            <div className="label">Setup levels {s.countertrend && <span className="text-amber-300">(countertrend)</span>}</div>
            <KV k={`Zone (${s.zone_type ?? "—"})`} v={`${fmtPrice(s.zone_low)} – ${fmtPrice(s.zone_high)}`} />
            <KV k={`Entry (${s.entry_mode ?? "—"})`} v={fmtPrice(s.entry)} />
            <KV k="Stop loss" v={fmtPrice(s.stop_loss)} />
            {s.tps.map((tp, i) => <KV key={i} k={`TP${i + 1}`} v={`${fmtPrice(tp)} (1:${s.rrs[i]})`} />)}
            <KV k="Sweep extreme" v={fmtPrice(s.sweep_extreme)} />
            <KV k="CHoCH level" v={fmtPrice(s.choch_level)} />
          </div>
          <div className="space-y-1">
            <div className="label">Score breakdown</div>
            {Object.entries(COMP_LABELS).map(([k, label]) => (
              <div key={k} className="flex items-center justify-between">
                <span className="text-slate-400">{label}</span>
                <span className={`font-mono ${(s.components[k] ?? 0) > 0 ? "text-long" : "text-slate-600"}`}>
                  {s.components[k] ?? 0}/{MAX[k]}
                </span>
              </div>
            ))}
          </div>
        </>
      ) : (
        <div className="text-slate-500 md:col-span-2">No active reversal structure on this instrument.</div>
      )}
    </div>
  );
}

function KV({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex justify-between gap-3">
      <span className="text-slate-400">{k}</span>
      <span className="font-mono">{v}</span>
    </div>
  );
}
