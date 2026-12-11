import { useState } from "react";

export interface Bar { key: string; label: string; value: number; display: string; detail?: string }

/** Horizontal bars. Each bar is a button: hover/focus shows a tooltip; click reports the key (drill-down). */
export function BarChart({ bars, selected, onSelect, unit }: {
  bars: Bar[]; selected?: string; onSelect?: (key: string) => void; unit: string;
}) {
  const [tip, setTip] = useState<{ bar: Bar; x: number; y: number } | null>(null);
  const max = Math.max(...bars.map((b) => b.value), 0);
  if (bars.length === 0) return <p className="py-6 text-center text-sm text-ink-2">No data for these filters.</p>;
  return (
    <div className="viz-root relative" onPointerLeave={() => setTip(null)}>
      <ul className="space-y-1.5" aria-label={`${unit} by group`}>
        {bars.map((b) => {
          const dim = selected && selected !== b.key;
          const body = (
            <>
              <span className="w-28 shrink-0 truncate text-left text-xs text-ink-2" title={b.label}>{b.label}</span>
              <span className="relative h-5 flex-1 rounded-sm bg-[var(--viz-grid)]/40">
                <span className="absolute inset-y-0 left-0 rounded-r-[4px]"
                  style={{ width: `${max ? Math.max((b.value / max) * 100, b.value > 0 ? 1.5 : 0) : 0}%`, background: "var(--viz-1)", opacity: dim ? 0.35 : 1,
                    outline: selected === b.key ? "2px solid var(--viz-1)" : undefined, outlineOffset: 1 }} />
              </span>
              <span className="w-16 shrink-0 text-right text-xs font-medium tabular-nums">{b.display}</span>
            </>
          );
          const common = {
            onPointerMove: (e: React.PointerEvent) => { const r = e.currentTarget.parentElement!.getBoundingClientRect(); setTip({ bar: b, x: e.clientX - r.left, y: e.clientY - r.top }); },
            onFocus: (e: React.FocusEvent) => setTip({ bar: b, x: 120, y: (e.currentTarget as HTMLElement).offsetTop }),
            onBlur: () => setTip(null),
          };
          return (
            <li key={b.key} className="relative">
              {onSelect
                ? <button type="button" aria-pressed={selected === b.key} aria-label={`${b.label}: ${b.display} ${unit}. ${selected === b.key ? "Clear filter" : "Filter dashboard to this group"}`}
                    onClick={() => onSelect(b.key)} className="flex w-full items-center gap-2 rounded py-0.5 hover:bg-surface-muted" {...common}>{body}</button>
                // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- focusable so keyboard users get the tooltip
                : <div tabIndex={0} className="flex w-full items-center gap-2 py-0.5" {...common}>{body}</div>}
            </li>);
        })}
      </ul>
      {tip && (
        <div className="viz-tip" style={{ left: Math.min(tip.x + 12, 260), top: tip.y + 12 }} role="tooltip">
          <div className="text-ink-2">{tip.bar.label}</div>
          <div className="text-base font-semibold">{tip.bar.display} <span className="text-xs font-normal text-ink-2">{unit}</span></div>
          {tip.bar.detail && <div className="text-ink-2">{tip.bar.detail}</div>}
          {onSelect && <div className="mt-1 text-ink-2">Click to {selected === tip.bar.key ? "clear" : "filter"}</div>}
        </div>)}
    </div>
  );
}
