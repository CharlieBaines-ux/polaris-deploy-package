import { useState } from "react";

export interface Segment { label: string; value: number; display: string; color: string }

/** One stacked bar (parts of a whole). Segments are separated by a 2px surface gap; hover shows each part. */
export function SegmentBar({ segments, unit }: { segments: Segment[]; unit: string }) {
  const [tip, setTip] = useState<{ s: Segment; x: number } | null>(null);
  const total = segments.reduce((a, s) => a + s.value, 0);
  return (
    <div className="viz-root relative" onPointerLeave={() => setTip(null)}>
      <div className="flex h-7 w-full overflow-hidden rounded" role="img"
        aria-label={segments.map((s) => `${s.label} ${s.display}`).join(", ")}>
        {segments.filter((s) => s.value > 0).map((s) => (
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- focusable so keyboard users get the tooltip
          <div key={s.label} tabIndex={0} style={{ width: `${total ? (s.value / total) * 100 : 0}%`, background: s.color, borderRight: "2px solid var(--viz-surface)" }}
            onPointerMove={(e) => setTip({ s, x: e.clientX - e.currentTarget.parentElement!.getBoundingClientRect().left })}
            onFocus={() => setTip({ s, x: 40 })} onBlur={() => setTip(null)} />))}
      </div>
      <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {segments.map((s) => (
          <li key={s.label} className="flex items-center gap-1.5">
            <span aria-hidden className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: s.color }} />
            <span className="text-ink-2">{s.label}</span> <span className="font-medium tabular-nums">{s.display}</span>
            <span className="text-ink-2">({total ? ((s.value / total) * 100).toFixed(0) : 0}%)</span>
          </li>))}
      </ul>
      {tip && (
        <div className="viz-tip" style={{ left: Math.min(Math.max(tip.x - 40, 0), 320), top: -52 }} role="tooltip">
          <div className="text-ink-2">{tip.s.label}</div>
          <div className="text-base font-semibold">{tip.s.display} <span className="text-xs font-normal text-ink-2">{unit}</span></div>
        </div>)}
    </div>
  );
}
