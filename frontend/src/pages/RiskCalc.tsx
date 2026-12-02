import { useEffect, useState, type ChangeEvent } from "react";
import { api, usePoll } from "../api";
import type { Signal } from "../types";
import { Card, ErrorBox, Field, fmtNum, fmtUsd } from "../components/ui";

type Result = {
  direction: string;
  account_equity: number;
  risk_pct: number;
  dollar_risk: number;
  position_size: number;
  contracts: number | null;
  notional_value: number;
  required_margin: number;
  leverage: number;
  estimated_fees: number;
  stop_distance: number;
  stop_distance_pct: number;
  potential_loss: number;
  potential_rewards: { tp: number; rr: number; reward_usd: number }[];
  est_liquidation_price: number;
  warnings: string[];
};

type SettingsResp = { settings: { risk: { account_balance: number; risk_pct: number; leverage: number; max_risk_pct: number } }; leverage_warning: string };

export default function RiskCalc() {
  const s = usePoll<SettingsResp>("/api/settings", 0);
  const open = usePoll<Signal[]>("/api/signals?status=open", 0);
  const [f, setF] = useState({ inst_id: "BTC-USDT-SWAP", entry: "", stop: "", tps: "", balance: "", risk_pct: "", leverage: "" });
  const [res, setRes] = useState<Result | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    const r = s.data?.settings.risk;
    if (r && f.balance === "") setF((x) => ({ ...x, balance: String(r.account_balance), risk_pct: String(r.risk_pct), leverage: String(r.leverage) }));
  }, [s.data, f.balance]);

  const fromSignal = (id: string) => {
    const sig = open.data?.find((x) => x.id === id);
    if (!sig) return;
    setF((x) => ({ ...x, inst_id: sig.inst_id, entry: String(sig.fill_price ?? sig.entry_price), stop: String(sig.current_sl), tps: [sig.tp1, sig.tp2, sig.tp3].join(", ") }));
  };

  const calc = async () => {
    setErr(null);
    try {
      setRes(
        await api<Result>("/api/risk/calc", {
          method: "POST",
          body: {
            inst_id: f.inst_id || null,
            entry: Number(f.entry),
            stop: Number(f.stop),
            tps: f.tps.split(/[,\s]+/).filter(Boolean).map(Number),
            balance: Number(f.balance) || null,
            risk_pct: Number(f.risk_pct) || null,
            leverage: Number(f.leverage) || null,
          },
        }),
      );
    } catch (e) {
      setRes(null);
      setErr((e as Error).message);
    }
  };

  const lev = Number(f.leverage);
  const set = (k: keyof typeof f) => (e: ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card title="Position size calculator">
        <div className="grid grid-cols-2 gap-3">
          {open.data && open.data.length > 0 && (
            <div className="col-span-2">
              <Field label="Load from active signal">
                <select className="input" defaultValue="" onChange={(e) => fromSignal(e.target.value)}>
                  <option value="" disabled>Choose…</option>
                  {open.data.map((x) => (
                    <option key={x.id} value={x.id}>{x.id} · {x.inst_id} {x.direction}</option>
                  ))}
                </select>
              </Field>
            </div>
          )}
          <div className="col-span-2">
            <Field label="Instrument (for OKX contract size)"><input className="input" value={f.inst_id} onChange={set("inst_id")} /></Field>
          </div>
          <Field label="Entry price"><input className="input font-mono" type="number" step="any" value={f.entry} onChange={set("entry")} /></Field>
          <Field label="Stop loss"><input className="input font-mono" type="number" step="any" value={f.stop} onChange={set("stop")} /></Field>
          <div className="col-span-2">
            <Field label="Take profits (comma separated)"><input className="input font-mono" value={f.tps} onChange={set("tps")} /></Field>
          </div>
          <Field label="Account balance"><input className="input font-mono" type="number" step="any" value={f.balance} onChange={set("balance")} /></Field>
          <Field label={`Risk % (max ${s.data?.settings.risk.max_risk_pct ?? 1}%)`}><input className="input font-mono" type="number" step="0.1" value={f.risk_pct} onChange={set("risk_pct")} /></Field>
          <Field label="Leverage (1–200×)" hint="Leverage changes margin, not risk">
            <input className="input font-mono" type="number" min="1" max="200" value={f.leverage} onChange={set("leverage")} />
          </Field>
          <div className="flex items-end">
            <button className="btn-primary w-full" onClick={calc} disabled={!f.entry || !f.stop}>Calculate</button>
          </div>
        </div>
        {lev >= 50 && <div className="mt-3 rounded-lg border border-short/50 bg-short/10 p-2 text-xs text-short">⚠ {s.data?.leverage_warning}</div>}
        <div className="mt-3"><ErrorBox error={err} /></div>
      </Card>
      <Card title="Result">
        {!res ? (
          <p className="py-8 text-center text-sm text-slate-500">Enter entry and stop, then Calculate. Size comes from the stop distance only.</p>
        ) : (
          <div className="space-y-3 text-sm">
            <div className="grid grid-cols-2 gap-x-6 gap-y-1.5">
              <KV k="Direction" v={res.direction} />
              <KV k="Account equity" v={fmtUsd(res.account_equity)} />
              <KV k="Risk" v={`${res.risk_pct}%`} />
              <KV k="Dollar risk" v={fmtUsd(res.dollar_risk, 4)} />
              <KV k="Position size" v={`${res.position_size}`} />
              <KV k="Contracts (OKX)" v={res.contracts == null ? "—" : `${res.contracts}`} />
              <KV k="Notional value" v={fmtUsd(res.notional_value)} />
              <KV k="Required margin" v={fmtUsd(res.required_margin, 4)} />
              <KV k="Leverage" v={`${res.leverage}× isolated`} />
              <KV k="Estimated fees" v={fmtUsd(res.estimated_fees, 4)} />
              <KV k="Stop distance" v={`${fmtNum(res.stop_distance, 6)} (${fmtNum(res.stop_distance_pct, 3)}%)`} />
              <KV k="Est. liquidation" v={fmtNum(res.est_liquidation_price, 6)} />
              <KV k="Potential loss" v={fmtUsd(-res.potential_loss, 4)} tone="short" />
            </div>
            {res.potential_rewards.length > 0 && (
              <div className="space-y-1 border-t border-ink-700 pt-2">
                {res.potential_rewards.map((r, i) => (
                  <KV key={i} k={`TP${i + 1} ${fmtNum(r.tp, 6)} (1:${r.rr})`} v={fmtUsd(r.reward_usd, 4)} tone="long" />
                ))}
              </div>
            )}
            {res.warnings.map((w) => (
              <div key={w} className="rounded-lg border border-amber-400/40 bg-amber-400/10 p-2 text-xs text-amber-200">⚠ {w}</div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}

function KV({ k, v, tone }: { k: string; v: string; tone?: "long" | "short" }) {
  return (
    <div className="flex justify-between gap-2">
      <span className="text-slate-400">{k}</span>
      <span className={`font-mono ${tone === "long" ? "text-long" : tone === "short" ? "text-short" : ""}`}>{v}</span>
    </div>
  );
}
