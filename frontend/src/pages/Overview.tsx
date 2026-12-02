import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, usePoll } from "../api";
import type { Live } from "../App";
import type { Report, RiskState } from "../types";
import { Badge, Card, DirBadge, ErrorBox, fmtNum, fmtUsd, SampleWarning, ScoreBar, Stat } from "../components/ui";

type OverviewData = {
  account_balance: number;
  paper_equity: number;
  daily_pnl: number;
  open_pnl: number;
  signals_today: number;
  open_signals: number;
  closed_signals: number;
  winning_signals: number;
  losing_signals: number;
  win_rate: number | null;
  profit_factor: number | string | null;
  total_r: number;
  avg_planned_rr: number | null;
  avg_realized_r: number | null;
  max_drawdown_r: number;
  min_trades: number;
  risk: RiskState;
};

export default function Overview({ live }: { live: Live }) {
  const { data, error, reload } = usePoll<OverviewData>("/api/overview", 15000, [live.version]);
  const an = usePoll<Report>("/api/analytics", 60000, [live.version]);
  const [bal, setBal] = useState("");
  const [saveErr, setSaveErr] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    if (data && bal === "") setBal(String(data.account_balance));
  }, [data, bal]);

  const saveBalance = async () => {
    setSaveErr(null);
    try {
      await api("/api/account", { method: "PATCH", body: { account_balance: Number(bal) } });
      setSaved(true);
      setTimeout(() => setSaved(false), 1500);
      reload();
    } catch (e) {
      setSaveErr((e as Error).message);
    }
  };

  const hot = live.scanner.filter((r) => ["SIGNAL", "DEVELOPING", "SWEEP"].includes(r.status)).sort((a, b) => (b.score ?? 0) - (a.score ?? 0));
  const risk = data?.risk;
  const pf = data?.profit_factor;

  return (
    <div className="space-y-4">
      <ErrorBox error={error} />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Account" className="lg:col-span-1">
          <div className="flex items-end gap-2">
            <label className="flex-1">
              <span className="label">Account balance (USDT)</span>
              <input className="input font-mono" type="number" min="1" step="any" value={bal} onChange={(e) => setBal(e.target.value)} />
            </label>
            <button className="btn-primary" onClick={saveBalance} disabled={!bal || Number(bal) <= 0}>
              {saved ? "Saved ✓" : "Save"}
            </button>
          </div>
          <ErrorBox error={saveErr} />
          <p className="mt-2 text-xs text-slate-500">Used for position sizing and paper trading. Never increase size to recover a loss.</p>
          {risk && (
            <div className="mt-3 space-y-1.5 text-sm">
              <Row k="Trades today" v={`${risk.trades_today}`} />
              <Row k="Daily loss used" v={`${fmtNum(risk.daily_loss_pct)}%`} warn={risk.kill_switch} />
              <Row k="Consecutive losses" v={`${risk.consecutive_losses}`} warn={risk.consecutive_losses > 0} />
              <Row k="Kill switch" v={risk.kill_switch ? "ENGAGED" : "off"} warn={risk.kill_switch} />
            </div>
          )}
        </Card>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:col-span-2">
          <Stat label="Daily P&L (paper)" value={fmtUsd(data?.daily_pnl)} tone={(data?.daily_pnl ?? 0) >= 0 ? "long" : "short"} sub={`open: ${fmtUsd(data?.open_pnl)}`} />
          <Stat label="Signals today" value={data?.signals_today ?? "—"} sub={`${data?.open_signals ?? 0} open`} />
          <Stat label="Paper equity" value={fmtUsd(data?.paper_equity)} />
          <Stat label="Winning signals" value={data?.winning_signals ?? "—"} tone="long" />
          <Stat label="Losing signals" value={data?.losing_signals ?? "—"} tone="short" />
          <Stat label="Win rate" value={data?.win_rate == null ? "—" : `${fmtNum(data.win_rate, 1)}%`} sub={`${data?.closed_signals ?? 0} closed`} />
          <Stat label="Profit factor" value={pf == null ? "—" : String(pf)} />
          <Stat label="Avg R:R (planned TP1)" value={data?.avg_planned_rr == null ? "—" : `1:${data.avg_planned_rr}`} sub={`realized avg ${fmtNum(data?.avg_realized_r)}R`} />
          <Stat label="Max drawdown" value={`${fmtNum(data?.max_drawdown_r)}R`} sub={`total ${fmtNum(data?.total_r)}R`} />
        </div>
      </div>
      {data && <SampleWarning n={data.closed_signals} min={data.min_trades} />}
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Live setups">
          {hot.length === 0 ? (
            <p className="py-6 text-center text-sm text-slate-500">No developing reversal setups right now. The scanner keeps watching.</p>
          ) : (
            <div className="divide-y divide-ink-700">
              {hot.slice(0, 8).map((r) => (
                <div key={r.inst_id} className="flex items-center gap-3 py-2 text-sm">
                  <span className="w-36 font-medium">{r.inst_id.replace("-USDT-SWAP", "")}</span>
                  <DirBadge d={r.direction} />
                  <Badge v={r.status} />
                  <span className="ml-auto"><ScoreBar score={r.score} /></span>
                </div>
              ))}
            </div>
          )}
        </Card>
        <Card title="Daily performance (paper, R)">
          {an.data && an.data.daily.length > 0 ? (
            <ResponsiveContainer width="100%" height={220}>
              <BarChart data={an.data.daily}>
                <CartesianGrid stroke="#1a2740" vertical={false} />
                <XAxis dataKey="period" tick={{ fill: "#64748b", fontSize: 11 }} />
                <YAxis tick={{ fill: "#64748b", fontSize: 11 }} />
                <Tooltip contentStyle={{ background: "#0a101c", border: "1px solid #26375a" }} />
                <Bar dataKey="r">
                  {an.data.daily.map((d) => (
                    <Cell key={d.period} fill={d.r >= 0 ? "#22c55e" : "#ef4444"} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          ) : (
            <p className="py-6 text-center text-sm text-slate-500">No closed paper trades yet.</p>
          )}
        </Card>
      </div>
    </div>
  );
}

function Row({ k, v, warn }: { k: string; v: string; warn?: boolean }) {
  return (
    <div className="flex justify-between">
      <span className="text-slate-400">{k}</span>
      <span className={`font-mono ${warn ? "text-short" : "text-slate-200"}`}>{v}</span>
    </div>
  );
}
