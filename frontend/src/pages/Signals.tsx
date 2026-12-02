import { useState } from "react";
import { usePoll } from "../api";
import type { Live } from "../App";
import type { Signal } from "../types";
import SignalDetail from "../components/SignalDetail";
import { Badge, Card, DirBadge, Empty, ErrorBox, fmtNum, fmtPrice, fmtTime, ScoreBar } from "../components/ui";

export default function Signals({ live }: { live: Live }) {
  const { data, error } = usePoll<Signal[]>("/api/signals?status=open", 10000, [live.version]);
  const [sel, setSel] = useState<string | null>(null);
  return (
    <div className="space-y-4">
      <ErrorBox error={error} />
      {data && data.length === 0 && (
        <Card>
          <Empty>No active signals. Signals appear only when every confirmation and risk filter passes.</Empty>
        </Card>
      )}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {data?.map((s) => {
          const long = s.direction === "LONG";
          return (
            <button key={s.id} onClick={() => setSel(s.id)} className={`card text-left transition-colors hover:border-accent/60 ${long ? "border-l-4 border-l-long" : "border-l-4 border-l-short"}`}>
              <div className="flex items-center gap-2">
                <span className="font-semibold">{s.inst_id.replace("-USDT-SWAP", "")}</span>
                <DirBadge d={s.direction} />
                <Badge v={s.status} />
                <span className="ml-auto"><ScoreBar score={s.score} /></span>
              </div>
              <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 text-sm">
                <KV k="Entry zone" v={`${fmtPrice(s.entry_low)}–${fmtPrice(s.entry_high)}`} />
                <KV k="Current" v={fmtPrice(s.last_price)} />
                <KV k="Stop" v={fmtPrice(s.current_sl)} tone="short" />
                <KV k="From entry" v={s.distance_from_entry_pct == null ? "—" : `${fmtNum(s.distance_from_entry_pct, 2)}%`} />
                <KV k={`TP1${s.tp1_hit ? " ✓" : ""}`} v={fmtPrice(s.tp1)} tone="long" />
                <KV k={`TP2${s.tp2_hit ? " ✓" : ""}`} v={fmtPrice(s.tp2)} tone="long" />
                <KV k={`TP3${s.tp3_hit ? " ✓" : ""}`} v={fmtPrice(s.tp3)} tone="long" />
                <KV k="Open R" v={s.open_r == null ? "—" : `${s.open_r > 0 ? "+" : ""}${s.open_r}R`} />
              </div>
              <div className="mt-2 text-xs text-slate-500">
                {s.id} · {fmtTime(s.created_at)} · grade {s.grade} · R:R 1:{s.rr1}/{s.rr2}/{s.rr3}
              </div>
            </button>
          );
        })}
      </div>
      {sel && <SignalDetail id={sel} onClose={() => setSel(null)} />}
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
