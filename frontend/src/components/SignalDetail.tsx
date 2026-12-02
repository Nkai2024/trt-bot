import { useEffect, useState } from "react";
import { api } from "../api";
import type { Signal } from "../types";
import { Badge, DirBadge, ErrorBox, fmtPrice, fmtTime, fmtUsd, fmtUtc } from "./ui";

type Detail = Signal & { paper_trade: Record<string, number | string | null> | null };

export default function SignalDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const [d, setD] = useState<Detail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api<Detail>(`/api/signals/${id}`).then(setD).catch((e) => setErr(e.message));
  }, [id]);
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);

  const pt = d?.paper_trade;
  return (
    <div className="fixed inset-0 z-40 flex items-end justify-center bg-black/60 p-0 sm:items-center sm:p-4" onClick={onClose}>
      <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-t-xl border border-ink-700 bg-ink-900 p-4 sm:rounded-xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-center gap-2">
          <h3 className="font-mono text-sm text-slate-300">{id}</h3>
          <button className="btn-ghost ml-auto" onClick={onClose}>Close</button>
        </div>
        <ErrorBox error={err} />
        {d && (
          <div className="space-y-4 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-base font-semibold">{d.inst_id}</span>
              <DirBadge d={d.direction} />
              <Badge v={d.status} />
              {d.outcome && <Badge v={d.outcome} />}
              <span className="ml-auto font-mono">Grade {d.grade} · {d.score}/100</span>
            </div>
            <div className="grid grid-cols-2 gap-x-6 gap-y-1 sm:grid-cols-3">
              <KV k="Entry zone" v={`${fmtPrice(d.entry_low)} – ${fmtPrice(d.entry_high)}`} />
              <KV k="Planned entry" v={fmtPrice(d.entry_price)} />
              <KV k="Fill" v={fmtPrice(d.fill_price)} />
              <KV k="Stop loss" v={fmtPrice(d.stop_loss)} />
              <KV k="Current stop" v={fmtPrice(d.current_sl)} />
              <KV k="Last price" v={fmtPrice(d.last_price)} />
              <KV k="TP1" v={`${fmtPrice(d.tp1)} (1:${d.rr1})${d.tp1_hit ? " ✓" : ""}`} />
              <KV k="TP2" v={`${fmtPrice(d.tp2)} (1:${d.rr2})${d.tp2_hit ? " ✓" : ""}`} />
              <KV k="TP3" v={`${fmtPrice(d.tp3)} (1:${d.rr3})${d.tp3_hit ? " ✓" : ""}`} />
              <KV k="Result" v={d.result_r == null ? "—" : `${d.result_r > 0 ? "+" : ""}${d.result_r}R`} />
              <KV k="Timeframes" v={`${d.setup_tf} / ${d.trend_tf}`} />
              <KV k="Risk" v={`${d.risk_pct}%`} />
            </div>
            <div className="text-xs text-slate-400">
              Signal: {fmtTime(d.created_at)} · {fmtUtc(d.created_at)} · Expires (if unfilled): {fmtUtc(d.expires_at)}
              <br />Invalidation: {d.invalidation_text}
              <br />
              <a className="text-accent hover:underline" href={`https://www.okx.com/trade-swap/${d.inst_id.toLowerCase()}`} target="_blank" rel="noreferrer noopener">
                Open on OKX ↗
              </a>
            </div>
            {pt && (
              <div>
                <div className="label">Paper trade (simulated)</div>
                <div className="grid grid-cols-2 gap-x-6 gap-y-1 sm:grid-cols-3">
                  <KV k="Size" v={`${Number(pt.qty).toPrecision(4)}`} />
                  <KV k="Notional" v={fmtUsd(Number(pt.notional))} />
                  <KV k="Margin" v={fmtUsd(Number(pt.margin))} />
                  <KV k="Risk" v={fmtUsd(Number(pt.risk_usd))} />
                  <KV k="Fees" v={fmtUsd(Number(pt.fees_usd), 4)} />
                  <KV k="P&L" v={fmtUsd(Number(pt.pnl_usd), 4)} />
                </div>
              </div>
            )}
            <div>
              <div className="label">Timeline</div>
              <ol className="space-y-1 border-l border-ink-600 pl-3">
                {d.events?.map((e, i) => (
                  <li key={i} className="flex gap-3">
                    <span className="w-32 shrink-0 text-xs text-slate-500">{fmtTime(e.at)}</span>
                    <span className="font-medium">{e.type.replace("_", " ")}</span>
                    <span className="ml-auto font-mono text-slate-400">{fmtPrice(e.price)}</span>
                  </li>
                ))}
              </ol>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function KV({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex justify-between gap-2">
      <span className="text-slate-400">{k}</span>
      <span className="font-mono">{v}</span>
    </div>
  );
}
