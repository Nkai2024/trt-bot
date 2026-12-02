import { useMemo, useState } from "react";
import { api, usePoll } from "../api";
import type { Live } from "../App";
import type { Signal } from "../types";
import SignalDetail from "../components/SignalDetail";
import { Badge, Card, DirBadge, Empty, ErrorBox, fmtPrice, fmtTime } from "../components/ui";

export default function History({ live }: { live: Live }) {
  const { data, error } = usePoll<Signal[]>("/api/signals?status=all&limit=1000", 30000, [live.version]);
  const [sel, setSel] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [dir, setDir] = useState("");
  const [outcome, setOutcome] = useState("");
  const rows = useMemo(
    () =>
      (data ?? []).filter(
        (s) =>
          (!q || s.inst_id.toLowerCase().includes(q.toLowerCase()) || s.id.toLowerCase().includes(q.toLowerCase())) &&
          (!dir || s.direction === dir) &&
          (!outcome || (outcome === "OPEN" ? s.status !== "CLOSED" : s.outcome === outcome)),
      ),
    [data, q, dir, outcome],
  );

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
    <Card
      title="Signal History"
      right={
        <button className="btn-ghost" onClick={exportJson} title="Download all signals, events and paper trades as JSON">
          Export JSON
        </button>
      }
    >
      <div className="mb-3 grid gap-2 sm:grid-cols-4">
        <input className="input" placeholder="Search instrument or ID" value={q} onChange={(e) => setQ(e.target.value)} />
        <select className="input" value={dir} onChange={(e) => setDir(e.target.value)}>
          <option value="">All directions</option>
          <option value="LONG">Long</option>
          <option value="SHORT">Short</option>
        </select>
        <select className="input" value={outcome} onChange={(e) => setOutcome(e.target.value)}>
          <option value="">All outcomes</option>
          <option value="OPEN">Open</option>
          <option value="WIN">Win</option>
          <option value="LOSS">Loss</option>
          <option value="BREAKEVEN">Breakeven</option>
          <option value="ENTRY_INVALID">Entry invalid</option>
          <option value="INVALIDATED">Invalidated</option>
        </select>
        <div className="self-center text-right text-xs text-slate-500">{rows.length} signals</div>
      </div>
      <ErrorBox error={error} />
      {rows.length === 0 ? (
        <Empty>No signals recorded yet.</Empty>
      ) : (
        <div className="-mx-4 overflow-x-auto">
          <table className="w-full">
            <thead className="border-b border-ink-700">
              <tr>
                <th className="th">Time</th>
                <th className="th">ID</th>
                <th className="th">Instrument</th>
                <th className="th">Side</th>
                <th className="th">Grade</th>
                <th className="th text-right">Entry</th>
                <th className="th text-right">Stop</th>
                <th className="th text-right">TP1</th>
                <th className="th">Status</th>
                <th className="th text-right">Result</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-ink-800">
              {rows.map((s) => (
                <tr key={s.id} className="cursor-pointer hover:bg-ink-850" onClick={() => setSel(s.id)}>
                  <td className="td text-slate-400">{fmtTime(s.created_at)}</td>
                  <td className="td font-mono text-xs">{s.id}</td>
                  <td className="td">{s.inst_id}</td>
                  <td className="td"><DirBadge d={s.direction} /></td>
                  <td className="td">{s.grade} <span className="text-slate-500">({s.score})</span></td>
                  <td className="td text-right font-mono">{fmtPrice(s.fill_price ?? s.entry_price)}</td>
                  <td className="td text-right font-mono">{fmtPrice(s.stop_loss)}</td>
                  <td className="td text-right font-mono">{fmtPrice(s.tp1)}</td>
                  <td className="td"><Badge v={s.outcome ?? s.status} /></td>
                  <td className={`td text-right font-mono ${(s.result_r ?? 0) > 0 ? "text-long" : (s.result_r ?? 0) < 0 ? "text-short" : ""}`}>
                    {s.result_r == null ? "—" : `${s.result_r > 0 ? "+" : ""}${s.result_r}R`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {sel && <SignalDetail id={sel} onClose={() => setSel(null)} />}
    </Card>
  );
}
