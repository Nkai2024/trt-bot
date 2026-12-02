import type { ReactNode } from "react";

export const fmtPrice = (x: number | null | undefined) => {
  if (x === null || x === undefined || Number.isNaN(x)) return "—";
  const a = Math.abs(x);
  if (a >= 1000) return x.toLocaleString(undefined, { maximumFractionDigits: 1 });
  if (a >= 1) return x.toLocaleString(undefined, { maximumFractionDigits: 4 });
  return x.toPrecision(5);
};
export const fmtNum = (x: number | null | undefined, d = 2) =>
  x === null || x === undefined || Number.isNaN(x) ? "—" : x.toLocaleString(undefined, { maximumFractionDigits: d });
export const fmtUsd = (x: number | null | undefined, d = 2) =>
  x === null || x === undefined ? "—" : `${x < 0 ? "-" : ""}$${Math.abs(x).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d })}`;
export const fmtBig = (x: number | null | undefined) => {
  if (x === null || x === undefined) return "—";
  if (x >= 1e9) return `$${(x / 1e9).toFixed(2)}B`;
  if (x >= 1e6) return `$${(x / 1e6).toFixed(1)}M`;
  if (x >= 1e3) return `$${(x / 1e3).toFixed(1)}K`;
  return `$${x.toFixed(0)}`;
};
export const fmtTime = (iso: string | null | undefined) => {
  if (!iso) return "—";
  const d = new Date(iso);
  return `${d.toLocaleString(undefined, { month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit" })}`;
};
export const fmtUtc = (iso: string | null | undefined) =>
  iso ? new Date(iso).toISOString().slice(0, 16).replace("T", " ") + " UTC" : "—";

export function Card({ title, right, children, className = "" }: { title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`card ${className}`}>
      {(title || right) && (
        <div className="mb-3 flex items-center justify-between gap-2">
          {title && <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-300">{title}</h2>}
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

export function Stat({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: "long" | "short" | "accent" }) {
  const color = tone === "long" ? "text-long" : tone === "short" ? "text-short" : tone === "accent" ? "text-accent" : "text-slate-100";
  return (
    <div className="rounded-xl border border-ink-700 bg-ink-900/80 p-3">
      <div className="text-[11px] uppercase tracking-wider text-slate-400">{label}</div>
      <div className={`mt-1 font-mono text-xl font-semibold ${color}`}>{value}</div>
      {sub && <div className="mt-0.5 text-xs text-slate-500">{sub}</div>}
    </div>
  );
}

export function DirBadge({ d }: { d?: string | null }) {
  if (!d) return <span className="text-slate-500">—</span>;
  return (
    <span className={`rounded px-1.5 py-0.5 text-xs font-bold ${d === "LONG" ? "bg-long/15 text-long" : "bg-short/15 text-short"}`}>
      {d === "LONG" ? "▲ LONG" : "▼ SHORT"}
    </span>
  );
}

const STATUS_TONE: Record<string, string> = {
  SIGNAL: "bg-accent/15 text-accent",
  DEVELOPING: "bg-amber-400/10 text-amber-300",
  SWEEP: "bg-indigo-400/10 text-indigo-300",
  REJECTED: "bg-slate-500/15 text-slate-300",
  FILTERED: "bg-slate-600/20 text-slate-400",
  DATA_ERROR: "bg-short/15 text-short",
  NONE: "text-slate-500",
  ACTIVE: "bg-accent/15 text-accent",
  PENDING: "bg-amber-400/10 text-amber-300",
  CLOSED: "bg-slate-600/20 text-slate-300",
  WIN: "bg-long/15 text-long",
  LOSS: "bg-short/15 text-short",
  BREAKEVEN: "bg-slate-500/15 text-slate-300",
  ENTRY_INVALID: "bg-slate-600/20 text-slate-400",
  INVALIDATED: "bg-slate-600/20 text-slate-400",
};

export function Badge({ v }: { v?: string | null }) {
  if (!v) return <span className="text-slate-500">—</span>;
  return <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${STATUS_TONE[v] ?? "bg-ink-700 text-slate-300"}`}>{v.replace("_", " ")}</span>;
}

export function ScoreBar({ score }: { score?: number }) {
  const s = score ?? 0;
  const c = s >= 85 ? "bg-long" : s >= 75 ? "bg-accent" : s >= 60 ? "bg-amber-400" : "bg-slate-600";
  return (
    <div className="flex items-center gap-2">
      <div className="h-1.5 w-16 overflow-hidden rounded bg-ink-700">
        <div className={`h-full ${c}`} style={{ width: `${s}%` }} />
      </div>
      <span className="font-mono text-xs">{s}</span>
    </div>
  );
}

export function ErrorBox({ error }: { error: string | null }) {
  if (!error) return null;
  return <div className="whitespace-pre-wrap rounded-lg border border-short/40 bg-short/10 p-2 text-sm text-short">{error}</div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="py-8 text-center text-sm text-slate-500">{children}</div>;
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="block">
      <span className="label">{label}</span>
      {children}
      {hint && <span className="mt-0.5 block text-[11px] text-slate-500">{hint}</span>}
    </label>
  );
}

export function SampleWarning({ n, min }: { n: number; min: number }) {
  if (n >= min) return null;
  return (
    <div className="rounded-lg border border-amber-400/40 bg-amber-400/10 p-3 text-sm text-amber-200">
      Only <b>{n}</b> completed trades. At least <b>{min}</b> are needed before these statistics are meaningful —
      treat everything below as anecdotal.
    </div>
  );
}
