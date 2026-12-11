import { useId } from "react";

export interface Option { value: string; label: string }

/** Checkbox list in a disclosure: pick any number of values. */
export function MultiSelect({ label, options, selected, onChange }: {
  label: string; options: Option[]; selected: string[]; onChange: (codes: string[]) => void;
}) {
  const id = useId();
  const toggle = (v: string) => onChange(selected.includes(v) ? selected.filter((s) => s !== v) : [...selected, v]);
  return (
    <details className="relative text-sm">
      <summary className="cursor-pointer border border-line rounded px-3 py-2 bg-white select-none" aria-label={`${label} filter, ${selected.length ? `${selected.length} selected` : "all"}`}>
        {label}{selected.length ? <span className="ml-1 rounded bg-brand-subtle px-1.5">{selected.length}</span> : <span className="text-ink-2"> · all</span>}
      </summary>
      <div className="absolute z-10 mt-1 w-64 max-h-64 overflow-auto bg-white border border-line rounded shadow p-2">
        <fieldset aria-labelledby={id}>
          <legend id={id} className="sr-only">{label}</legend>
          {options.length === 0 && <p className="text-ink-2 px-1">No options.</p>}
          {options.map((o) => (
            <label key={o.value} className="flex items-center gap-2 px-1 py-0.5 hover:bg-surface-muted rounded">
              <input type="checkbox" checked={selected.includes(o.value)} onChange={() => toggle(o.value)} />{o.label}
            </label>))}
        </fieldset>
        {selected.length > 0 && <button type="button" className="mt-1 text-xs underline" onClick={() => onChange([])}>Clear {label.toLowerCase()}</button>}
      </div>
    </details>
  );
}
