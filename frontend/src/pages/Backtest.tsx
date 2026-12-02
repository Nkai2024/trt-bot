import { useEffect, useState } from "react";
import { api, usePoll } from "../api";
import type { Report, Summary } from "../types";
import ReportView from "../components/ReportView";
import { Badge, Card, DirBadge, ErrorBox, Field, fmtNum, fmtPrice, fmtTime } from "../components/ui";

type Run = { id: number; status: string; progress: string; error: string | null; created_at: string; params: Record<string, unknown>; summary?: Summary };
type BtTrade = { inst_id: string; direction: string; setup_tf: string; closed_at: string; entry_time: number; r: number; outcome: string; exit_reason: string; score: number; entry: number; stop: number; planned_rr: number[] };
type RunDetail = {
  id: number;
  status: string;
  progress: string;
  error: string | null;
  result: (Report & {
    trades_list: BtTrade[];
    candidate_trades: number;
    skipped_by_risk_rules: number;
    assumptions: string[];
    period: { from: string; to: string; days: number };
    engine_stats: Record<string, { evaluations: number; signals: number; unfilled: number; funding_points: number }>;
    runtime_sec: number;
  }) | null;
};

const ALL_TF = ["5m", "15m", "30m", "1H"];

export default function Backtest() {
  const runs = usePoll<Run[]>("/api/backtest", 4000);
  const [insts, setInsts] = useState("BTC-USDT-SWAP, ETH-USDT-SWAP, SOL-USDT-SWAP");
  const [days, setDays] = useState(30);
  const [tfs, setTfs] = useState<string[]>(["15m"]);
  const [funding, setFunding] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [sel, setSel] = useState<number | null>(null);
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const running = runs.data?.some((r) => r.status === "RUNNING");

  useEffect(() => {
    if (sel == null) return;
    let stop = false;
    const load = async () => {
      const d = await api<RunDetail>(`/api/backtest/${sel}`);
      if (!stop) setDetail(d);
      if (!stop && d.status === "RUNNING") setTimeout(load, 3000);
    };
    load().catch((e) => setErr(e.message));
    return () => {
      stop = true;
    };
  }, [sel]);

  const start = async () => {
    setErr(null);
    try {
      const r = await api<{ id: number }>("/api/backtest", {
        method: "POST",
        body: { instruments: insts.split(/[,\s]+/).filter(Boolean).map((s) => s.toUpperCase()), days, setup_timeframes: tfs, include_funding: funding },
      });
      setSel(r.id);
      runs.reload();
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const cancel = async (id: number) => {
    await api(`/api/backtest/${id}/cancel`, { method: "POST" }).catch((e) => setErr(e.message));
    runs.reload();
  };

  const res = detail?.result;
  return (
    <div className="space-y-4">
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="New backtest" className="lg:col-span-1">
          <div className="space-y-3">
            <Field label="Instruments" hint="Comma separated OKX USDT perpetuals, max 10">
              <input className="input" value={insts} onChange={(e) => setInsts(e.target.value)} />
            </Field>
            <Field label={`History: ${days} days`} hint="Real OKX candles, cached locally after the first download">
              <input type="range" min={3} max={180} value={days} onChange={(e) => setDays(Number(e.target.value))} className="w-full accent-cyan-400" />
            </Field>
            <div>
              <span className="label">Setup timeframes</span>
              <div className="flex flex-wrap gap-2">
                {ALL_TF.map((t) => (
                  <label key={t} className="flex items-center gap-1 text-sm">
                    <input type="checkbox" checked={tfs.includes(t)} onChange={(e) => setTfs(e.target.checked ? [...tfs, t] : tfs.filter((x) => x !== t))} />
                    {t}
                  </label>
                ))}
              </div>
            </div>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={funding} onChange={(e) => setFunding(e.target.checked)} /> Include funding fees (where OKX history exists)
            </label>
            <button className="btn-primary w-full" onClick={start} disabled={running || tfs.length === 0}>
              {running ? "A backtest is running…" : "Run backtest"}
            </button>
            <ErrorBox error={err} />
            <p className="text-xs text-slate-500">Uses current strategy and risk settings. Same engine as live; completed candles only.</p>
          </div>
        </Card>
        <Card title="Runs" className="lg:col-span-2">
          <div className="-mx-4 max-h-80 overflow-auto">
            <table className="w-full">
              <thead className="border-b border-ink-700">
                <tr>
                  <th className="th">#</th>
                  <th className="th">Started</th>
                  <th className="th">Instruments</th>
                  <th className="th">Days</th>
                  <th className="th">Status</th>
                  <th className="th text-right">Trades</th>
                  <th className="th text-right">Total R</th>
                  <th className="th" />
                </tr>
              </thead>
              <tbody className="divide-y divide-ink-800">
                {runs.data?.map((r) => (
                  <tr key={r.id} className={`cursor-pointer hover:bg-ink-850 ${sel === r.id ? "bg-ink-850" : ""}`} onClick={() => setSel(r.id)}>
                    <td className="td font-mono">{r.id}</td>
                    <td className="td text-slate-400">{fmtTime(r.created_at)}</td>
                    <td className="td max-w-[14rem] truncate text-xs">{(r.params.instruments as string[]).map((i) => i.replace("-USDT-SWAP", "")).join(", ")}</td>
                    <td className="td">{String(r.params.days)}</td>
                    <td className="td">
                      <Badge v={r.status} /> {r.status === "RUNNING" && <span className="text-xs text-slate-500">{r.progress}</span>}
                    </td>
                    <td className="td text-right font-mono">{r.summary?.trades ?? "—"}</td>
                    <td className={`td text-right font-mono ${(r.summary?.total_r ?? 0) >= 0 ? "text-long" : "text-short"}`}>{r.summary ? fmtNum(r.summary.total_r) : "—"}</td>
                    <td className="td">
                      {r.status === "RUNNING" && (
                        <button className="btn-danger" onClick={(e) => { e.stopPropagation(); cancel(r.id); }}>Cancel</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {runs.data?.length === 0 && <p className="py-6 text-center text-sm text-slate-500">No backtests yet.</p>}
          </div>
        </Card>
      </div>
      {detail && detail.status === "FAILED" && <ErrorBox error={`Backtest #${detail.id} failed: ${detail.error}`} />}
      {detail && detail.status === "RUNNING" && <Card><p className="text-sm text-slate-400">Backtest #{detail.id} running — {detail.progress}</p></Card>}
      {res && (
        <>
          <Card title={`Backtest #${detail!.id} — ${res.period.days} days`}>
            <div className="grid gap-2 text-xs text-slate-400 md:grid-cols-2">
              <div>
                Period: {res.period.from.slice(0, 16)} → {res.period.to.slice(0, 16)} UTC<br />
                Candidate trades: {res.candidate_trades} · Skipped by daily risk rules: {res.skipped_by_risk_rules} · Runtime {res.runtime_sec}s
              </div>
              <ul className="list-disc pl-4">{res.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
            </div>
          </Card>
          <ReportView rep={res} />
          <Card title="Trades">
            <div className="-mx-4 max-h-96 overflow-auto">
              <table className="w-full">
                <thead className="sticky top-0 border-b border-ink-700 bg-ink-900">
                  <tr>
                    <th className="th">Entry time</th>
                    <th className="th">Instrument</th>
                    <th className="th">TF</th>
                    <th className="th">Side</th>
                    <th className="th text-right">Score</th>
                    <th className="th text-right">Entry</th>
                    <th className="th text-right">Stop</th>
                    <th className="th">Exit</th>
                    <th className="th text-right">R (net)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-ink-800">
                  {res.trades_list.map((t, i) => (
                    <tr key={i}>
                      <td className="td text-slate-400">{fmtTime(new Date(t.entry_time).toISOString())}</td>
                      <td className="td">{t.inst_id.replace("-USDT-SWAP", "")}</td>
                      <td className="td">{t.setup_tf}</td>
                      <td className="td"><DirBadge d={t.direction} /></td>
                      <td className="td text-right font-mono">{t.score}</td>
                      <td className="td text-right font-mono">{fmtPrice(t.entry)}</td>
                      <td className="td text-right font-mono">{fmtPrice(t.stop)}</td>
                      <td className="td text-xs">{t.exit_reason}</td>
                      <td className={`td text-right font-mono ${t.r >= 0 ? "text-long" : "text-short"}`}>{fmtNum(t.r, 3)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}
    </div>
  );
}
