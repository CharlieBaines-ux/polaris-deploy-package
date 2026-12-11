import { useId, useState, type ReactNode } from "react";

/** A titled card holding a chart plus a table view of the same numbers (the chart never gates the data). */
export function ChartCard({ title, subtitle, controls, chart, table, className = "" }: {
  title: string; subtitle?: ReactNode; controls?: ReactNode; chart: ReactNode; table: ReactNode; className?: string;
}) {
  const [asTable, setAsTable] = useState(false);
  const id = useId();
  return (
    <section className={`bg-white border border-line rounded-lg p-4 min-w-0 ${className}`} aria-labelledby={id}>
      <div className="flex flex-wrap items-start gap-x-4 gap-y-2">
        <div className="min-w-0 mr-auto">
          <h3 id={id} className="font-semibold">{title}</h3>
          {subtitle && <p className="text-xs text-ink-2">{subtitle}</p>}
        </div>
        {controls}
        <button type="button" aria-pressed={asTable} onClick={() => setAsTable((v) => !v)}
          className="rounded border border-line px-2 py-1 text-xs hover:bg-surface-muted">{asTable ? "Show chart" : "Show table"}</button>
      </div>
      <div className="mt-3">{asTable ? <div className="overflow-x-auto">{table}</div> : chart}</div>
    </section>
  );
}

/** Small segmented control (radio-group semantics) used for metric / dimension switches. */
export function Segmented<T extends string>({ label, value, options, onChange }: {
  label: string; value: T; options: { value: T; label: string }[]; onChange: (v: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex rounded border border-line overflow-hidden text-xs">
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={o.value === value} onClick={() => onChange(o.value)}
          className={`px-2 py-1 ${o.value === value ? "bg-brand text-white" : "bg-white hover:bg-surface-muted"}`}>{o.label}</button>))}
    </div>
  );
}
