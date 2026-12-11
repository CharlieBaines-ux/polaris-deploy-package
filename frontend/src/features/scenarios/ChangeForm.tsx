import { useState, type FormEvent } from "react";
import { CHANGE_TYPES, toParams } from "./changeTypes";
import { TeamPicker } from "./TeamPicker";

const field = "mt-1 block w-full border border-line rounded px-3 py-2 bg-white text-sm";

export function ChangeForm({ periods, busy, onAdd }: {
  periods: string[]; busy: boolean; onAdd: (type: string, period: string, params: Record<string, unknown>) => Promise<boolean>;
}) {
  const [type, setType] = useState("add_headcount");
  const [period, setPeriod] = useState(periods[0] ?? "");
  const [values, setValues] = useState<Record<string, string>>({});
  const [invalid, setInvalid] = useState<string | null>(null);
  const def = CHANGE_TYPES[type];

  async function submit(e: FormEvent) {
    e.preventDefault();
    let params: Record<string, unknown>;
    try { params = toParams(def.fields, values); setInvalid(null); } catch (err) { setInvalid((err as Error).message); return; }
    const each = def.fields.find((f) => f.each);
    if (each) {  // one change per selected person (the engine takes a single employee for FTE changes)
      const ids = (params[each.name] as string[] | undefined) ?? [];
      if (!ids.length) { setInvalid(`${each.label}: select at least one person`); return; }
      let ok = true;
      for (const id of ids) { if (!(ok = await onAdd(type, period, { ...params, [each.name]: id }))) break; }
      if (ok) setValues({});
      return;
    }
    if (await onAdd(type, period, params)) setValues({});
  }

  return (
    <form onSubmit={submit} className="mt-3 bg-white border border-line rounded-lg p-4" aria-label="Add a change">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="text-sm">Change
          <select className={field} value={type} onChange={(e) => { setType(e.target.value); setValues({}); }}>
            {Object.entries(CHANGE_TYPES).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
          </select>
        </label>
        <label className="text-sm">From month
          <select className={field} value={period} onChange={(e) => setPeriod(e.target.value)}>
            {periods.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
        </label>
        {def.fields.map((f) => f.kind === "ids" ? (
          <TeamPicker key={f.name} label={`${f.label}${f.optional ? " (optional)" : ""}${f.hint ? ` · ${f.hint}` : ""}`} value={values[f.name] ?? ""}
            onChange={(v) => setValues({ ...values, [f.name]: v })} />
        ) : (
          <label key={f.name} className="text-sm">
            {f.label}{f.optional ? " (optional)" : ""}{f.hint ? <span className="text-ink-2"> · {f.hint}</span> : null}
            <input className={field} required={!f.optional} value={values[f.name] ?? ""}
                  inputMode={f.kind === "number" ? "decimal" : undefined} maxLength={f.kind === "currency" ? 3 : 200}
                  onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
          </label>
        ))}
      </div>
      {invalid && <p role="alert" className="mt-2 text-danger text-sm">{invalid}</p>}
      <button disabled={busy} className="mt-3 bg-brand hover:bg-brand-hover text-white rounded px-4 py-2 text-sm disabled:opacity-60">
        Add change
      </button>
    </form>
  );
}
