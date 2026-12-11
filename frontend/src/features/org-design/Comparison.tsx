import { useState } from "react";
import { money, num } from "../../components/metrics";
import type { Comparison as Data, CompareRow, Owner, Status, UnitFigures } from "./api";
import { delta, filterCompare, LEVEL_LABEL } from "./model";

const TONE: Record<Status, string> = {
  added: "bg-success/10 text-success", removed: "bg-danger/10 text-danger", moved: "bg-warning/10 text-warning",
  renamed: "bg-warning/10 text-warning", changed: "bg-brand-subtle text-brand", unchanged: "text-ink-2",
};
const cell = "px-3 py-1.5 text-right tabular-nums whitespace-nowrap";
const ownerText = (o: Owner[] | undefined) => (o ?? []).map((x) => x.employee_id).join(", ") || "—";

function Pair({ a, b, dp = 0, format }: { a: string | number | null | undefined; b: string | number | null | undefined; dp?: number; format?: (v: string) => string }) {
  const show = (v: string | number | null | undefined) => (v === null || v === undefined ? "—" : format ? format(String(v)) : num(v, dp));
  const d = delta(a, b);
  return (
    <td className={cell}>
      {show(a)} → {show(b)}
      {d !== null && d !== 0 && <span className="ml-1 text-xs text-ink-2">({d > 0 ? "+" : ""}{format ? format(String(d)) : num(d, dp)})</span>}
    </td>
  );
}

export function Comparison({ data }: { data: Data }) {
  const [changedOnly, setChangedOnly] = useState(true);
  const rows = filterCompare(data.units, changedOnly);
  const ccy = data.currency ?? "";
  const fmt = (v: string) => money(v, ccy);
  const f = (r: CompareRow, k: keyof UnitFigures) => [r.live?.[k], r.proposed?.[k]] as const;
  return (
    <section className="mt-4" aria-labelledby="cmp-h">
      <div className="flex flex-wrap items-baseline gap-3">
        <h2 id="cmp-h" className="text-lg font-semibold">Current vs proposed</h2>
        <label className="text-sm flex items-center gap-2"><input type="checkbox" checked={changedOnly} onChange={(e) => setChangedOnly(e.target.checked)} />Changed units only</label>
        <span className="text-sm text-ink-2">Headcount {num(data.totals.live.headcount ?? 0)} → {num(data.totals.proposed.headcount ?? 0)} · FTE {num(data.totals.live.fte ?? "0", 2)} → {num(data.totals.proposed.fte ?? "0", 2)}</span>
      </div>
      {data.skipped_changes.map((s) => <p key={s.seq} role="alert" className="mt-1 text-sm text-danger">Change {s.seq} no longer fits the live structure and was skipped: {s.reason}</p>)}
      {!data.cost_available && data.cost_unavailable_reason && <p className="mt-1 text-sm text-ink-2">Cost not shown: {data.cost_unavailable_reason}</p>}
      {rows.length === 0 ? <p className="mt-2 text-ink-2">No unit changes.</p> : (
        <div className="mt-2 bg-white border border-line rounded-lg overflow-x-auto">
          <table className="min-w-full text-sm">
            <caption className="sr-only">Units in the live and proposed structures</caption>
            <thead className="bg-surface-muted text-left">
              <tr>
                <th scope="col" className="px-3 py-2">Unit</th><th scope="col" className="px-3 py-2">Change</th>
                <th scope="col" className="px-3 py-2">Parent</th><th scope="col" className={cell}>Headcount</th>
                <th scope="col" className={cell}>FTE</th><th scope="col" className={cell}>Approved FTE</th>
                <th scope="col" className={cell}>Vacant FTE</th><th scope="col" className={cell}>Open vacancies</th>
                {data.cost_available && <th scope="col" className={cell}>Annual cost ({ccy})</th>}
                <th scope="col" className="px-3 py-2">SLT owner</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const name = r.proposed?.name ?? r.live?.name ?? r.code;
                return (
                  <tr key={`${r.level}:${r.code}`} className="border-t border-line align-top">
                    <th scope="row" className="px-3 py-1.5 text-left font-normal whitespace-nowrap">
                      {r.live && r.proposed && r.live.name !== r.proposed.name ? <><s className="text-ink-2">{r.live.name}</s> {name}</> : name}
                      <span className="block text-xs text-ink-2">{r.code} · {LEVEL_LABEL[r.level]}</span>
                    </th>
                    <td className="px-3 py-1.5">{r.status.map((s) => <span key={s} className={`mr-1 inline-block rounded px-1.5 text-xs ${TONE[s]}`}>{s}</span>)}</td>
                    <td className="px-3 py-1.5 whitespace-nowrap">{r.live?.parent_code ?? "—"}{r.live?.parent_code !== r.proposed?.parent_code ? ` → ${r.proposed?.parent_code ?? "—"}` : ""}</td>
                    <Pair a={f(r, "headcount")[0] as number} b={f(r, "headcount")[1] as number} />
                    <Pair a={f(r, "fte")[0] as string} b={f(r, "fte")[1] as string} dp={2} />
                    <Pair a={f(r, "approved_fte")[0] as string} b={f(r, "approved_fte")[1] as string} dp={2} />
                    <Pair a={f(r, "vacant_fte")[0] as string} b={f(r, "vacant_fte")[1] as string} dp={2} />
                    <Pair a={f(r, "open_vacancies")[0] as number} b={f(r, "open_vacancies")[1] as number} />
                    {data.cost_available && <Pair a={f(r, "cost")[0] as string} b={f(r, "cost")[1] as string} format={fmt} />}
                    <td className="px-3 py-1.5 whitespace-nowrap">{ownerText(r.live?.slt_owners)}{ownerText(r.live?.slt_owners) !== ownerText(r.proposed?.slt_owners) ? ` → ${ownerText(r.proposed?.slt_owners)}` : ""}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {data.notes.map((n) => <p key={n} className="mt-1 text-sm text-ink-2">{n}</p>)}
    </section>
  );
}
