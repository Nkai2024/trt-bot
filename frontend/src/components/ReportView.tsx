import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { Report, Summary } from "../types";
import { Card, fmtNum, fmtUsd, SampleWarning, Stat } from "./ui";

const tip = { contentStyle: { background: "#0a101c", border: "1px solid #26375a", fontSize: 12 } };
const axis = { tick: { fill: "#64748b", fontSize: 11 } };

export default function ReportView({ rep, minTrades = 100, showMoney = true }: { rep: Report; minTrades?: number; showMoney?: boolean }) {
  const [period, setPeriod] = useState<"daily" | "weekly" | "monthly">("daily");
  const s = rep.summary;
  let cum = 0;
  const equity = rep.daily.map((d) => ({ period: d.period, r: (cum = Math.round((cum + d.r) * 1000) / 1000) }));
  return (
    <div className="space-y-4">
      <SampleWarning n={s.trades} min={minTrades} />
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-6">
        <Stat label="Trades" value={s.trades} sub={`${s.wins}W / ${s.losses}L / ${s.breakeven}BE`} />
        <Stat label="Win rate" value={s.win_rate == null ? "—" : `${fmtNum(s.win_rate, 1)}%`} />
        <Stat label="Profit factor" value={s.profit_factor == null ? "—" : String(s.profit_factor)} />
        <Stat label="Total R" value={`${s.total_r > 0 ? "+" : ""}${fmtNum(s.total_r)}R`} tone={s.total_r >= 0 ? "long" : "short"} />
        <Stat label="Expectancy" value={s.expectancy_r == null ? "—" : `${fmtNum(s.expectancy_r, 3)}R`} sub="avg R per trade" />
        <Stat label="Max drawdown" value={`${fmtNum(s.max_drawdown_r)}R`} sub={s.max_drawdown_pct != null ? `${fmtNum(s.max_drawdown_pct)}%` : undefined} />
        {showMoney && s.net_pnl != null && (
          <>
            <Stat label="Net P&L" value={fmtUsd(s.net_pnl)} tone={s.net_pnl >= 0 ? "long" : "short"} />
            <Stat label="Net return" value={`${fmtNum(s.net_return_pct)}%`} />
            <Stat label="End balance" value={fmtUsd(s.end_balance)} />
          </>
        )}
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Cumulative R">
          {equity.length ? (
            <ResponsiveContainer width="100%" height={220}>
              <LineChart data={equity}>
                <CartesianGrid stroke="#1a2740" vertical={false} />
                <XAxis dataKey="period" {...axis} />
                <YAxis {...axis} />
                <Tooltip {...tip} />
                <Line dataKey="r" stroke="#22d3ee" dot={false} strokeWidth={2} />
              </LineChart>
            </ResponsiveContainer>
          ) : (
            <Nothing />
          )}
        </Card>
        <Card
          title="Performance by period (R)"
          right={
            <div className="flex gap-1">
              {(["daily", "weekly", "monthly"] as const).map((p) => (
                <button key={p} className={`rounded px-2 py-0.5 text-xs ${period === p ? "bg-accent/15 text-accent" : "text-slate-400"}`} onClick={() => setPeriod(p)}>
                  {p}
                </button>
              ))}
            </div>
          }
        >
          {rep[period].length ? (
            <ResponsiveContainer width="100%" height={220}>
              <BarChart data={rep[period]}>
                <CartesianGrid stroke="#1a2740" vertical={false} />
                <XAxis dataKey="period" {...axis} />
                <YAxis {...axis} />
                <Tooltip {...tip} />
                <Bar dataKey="r">
                  {rep[period].map((d) => (
                    <Cell key={d.period} fill={d.r >= 0 ? "#22c55e" : "#ef4444"} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          ) : (
            <Nothing />
          )}
        </Card>
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <Breakdown title="Long vs short" rows={rep.by_direction} />
        <Breakdown title="By instrument" rows={rep.by_instrument} />
        <Breakdown title="By timeframe" rows={rep.by_timeframe} />
      </div>
    </div>
  );
}

function Nothing() {
  return <p className="py-8 text-center text-sm text-slate-500">No completed trades yet.</p>;
}

function Breakdown({ title, rows }: { title: string; rows: Record<string, Summary> }) {
  const entries = Object.entries(rows);
  return (
    <Card title={title}>
      {entries.length === 0 ? (
        <Nothing />
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-xs text-slate-400">
              <th className="py-1 text-left font-normal" />
              <th className="py-1 text-right font-normal">Trades</th>
              <th className="py-1 text-right font-normal">Win%</th>
              <th className="py-1 text-right font-normal">PF</th>
              <th className="py-1 text-right font-normal">R</th>
            </tr>
          </thead>
          <tbody>
            {entries.map(([k, v]) => (
              <tr key={k} className="border-t border-ink-800">
                <td className="py-1">{k.replace("-USDT-SWAP", "")}</td>
                <td className="py-1 text-right font-mono">{v.trades}</td>
                <td className="py-1 text-right font-mono">{v.win_rate == null ? "—" : fmtNum(v.win_rate, 0)}</td>
                <td className="py-1 text-right font-mono">{v.profit_factor ?? "—"}</td>
                <td className={`py-1 text-right font-mono ${v.total_r >= 0 ? "text-long" : "text-short"}`}>{fmtNum(v.total_r)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}
