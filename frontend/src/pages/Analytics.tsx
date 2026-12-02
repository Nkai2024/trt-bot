import { usePoll } from "../api";
import type { Live } from "../App";
import type { Report } from "../types";
import ReportView from "../components/ReportView";
import { Badge, Card, DirBadge, ErrorBox, fmtPrice, fmtTime, fmtUsd } from "../components/ui";

type PaperTrade = {
  id: number;
  signal_id: string;
  inst_id: string;
  direction: string;
  entry: number | null;
  stop_loss: number;
  qty: number;
  notional: number;
  fees_usd: number;
  pnl_usd: number;
  r_multiple: number | null;
  status: string;
  outcome: string | null;
  created_at: string;
  closed_at: string | null;
};

export default function Analytics({ live }: { live: Live }) {
  const rep = usePoll<Report & { min_trades: number }>("/api/analytics", 60000, [live.version]);
  const pts = usePoll<PaperTrade[]>("/api/paper/trades?limit=200", 30000, [live.version]);
  return (
    <div className="space-y-4">
      <div className="rounded-lg border border-ink-700 bg-ink-900 p-3 text-xs text-slate-400">
        Paper trading simulates every signal with live OKX prices — no orders are sent. Fees and slippage from Settings are
        included. Statistics below come only from completed paper trades.
      </div>
      <ErrorBox error={rep.error} />
      {rep.data && <ReportView rep={rep.data} minTrades={rep.data.min_trades} />}
      <Card title="Paper trades">
        <div className="-mx-4 overflow-x-auto">
          <table className="w-full">
            <thead className="border-b border-ink-700">
              <tr>
                <th className="th">Opened</th>
                <th className="th">Signal</th>
                <th className="th">Instrument</th>
                <th className="th">Side</th>
                <th className="th text-right">Entry</th>
                <th className="th text-right">Size</th>
                <th className="th text-right">Fees</th>
                <th className="th text-right">P&L</th>
                <th className="th text-right">R</th>
                <th className="th">Outcome</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-ink-800">
              {(pts.data ?? []).map((p) => (
                <tr key={p.id}>
                  <td className="td text-slate-400">{fmtTime(p.created_at)}</td>
                  <td className="td font-mono text-xs">{p.signal_id}</td>
                  <td className="td">{p.inst_id}</td>
                  <td className="td"><DirBadge d={p.direction} /></td>
                  <td className="td text-right font-mono">{fmtPrice(p.entry)}</td>
                  <td className="td text-right font-mono">{p.qty.toPrecision(4)}</td>
                  <td className="td text-right font-mono">{fmtUsd(p.fees_usd, 4)}</td>
                  <td className={`td text-right font-mono ${p.pnl_usd >= 0 ? "text-long" : "text-short"}`}>{fmtUsd(p.pnl_usd, 4)}</td>
                  <td className="td text-right font-mono">{p.r_multiple ?? "—"}</td>
                  <td className="td"><Badge v={p.outcome ?? p.status} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          {pts.data?.length === 0 && <p className="py-6 text-center text-sm text-slate-500">No paper trades yet.</p>}
        </div>
      </Card>
    </div>
  );
}
