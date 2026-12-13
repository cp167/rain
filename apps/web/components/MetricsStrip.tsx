"use client";

// The numbers for the last reply, laid out like instrument readouts.
// They come straight from the server's metrics event, so they're measured,
// not estimated.

import type { TurnMetrics } from "@/lib/useRain";

function Cell({ label, value, unit }: { label: string; value: string; unit?: string }) {
  return (
    <div className="min-w-[88px] border-l border-cyan-400/15 pl-3">
      <p className="text-[9px] uppercase tracking-[0.25em] text-neutral-500">{label}</p>
      <p className="text-sm text-cyan-100/90">
        {value}
        {unit && <span className="ml-0.5 text-[10px] text-neutral-500">{unit}</span>}
      </p>
    </div>
  );
}

export default function MetricsStrip({ metrics }: { metrics: TurnMetrics | null }) {
  const show = (n: number | null | undefined) => (n === null || n === undefined ? "–" : String(n));
  return (
    <div className="flex flex-wrap items-end justify-center gap-x-5 gap-y-2 font-mono">
      <Cell label="First token" value={show(metrics?.ttftMs)} unit="ms" />
      <Cell label="Total" value={show(metrics?.totalMs)} unit="ms" />
      <Cell label="Tokens in" value={show(metrics?.inputTokens)} />
      <Cell label="Tokens out" value={show(metrics?.outputTokens)} />
      <Cell label="Tools" value={show(metrics?.toolCalls)} />
      <Cell
        label="Memory"
        value={metrics ? `${metrics.memoriesUsed}` : "–"}
        unit={metrics?.memoryMs != null ? ` · ${metrics.memoryMs}ms` : undefined}
      />
    </div>
  );
}
