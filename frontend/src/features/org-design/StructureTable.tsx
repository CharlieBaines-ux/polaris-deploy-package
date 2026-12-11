import { useEffect, useState } from "react";
import { money, num } from "../../components/metrics";
import type { OrgNode, Owner, Structure } from "./api";
import { keysTo, LEVEL_LABEL, nodeKey, toggle, visibleRows } from "./model";

/** One line per cell: the largest owner, then "+N more"; the full list is in the tooltip. */
const owners = (list: Owner[]) => list.length === 0 ? <span className="text-ink-2">—</span> : (
  <span className="block max-w-[16rem] truncate" title={list.map((o) => `${o.employee_id}${o.job_title ? ` (${o.job_title})` : ""}: ${o.headcount}`).join("\n")}>
    {list[0].employee_id}{list[0].job_title ? ` · ${list[0].job_title}` : ""}{list.length > 1 ? ` +${list.length - 1}` : ""}
  </span>
);

const cell = "px-3 py-1.5 text-right tabular-nums whitespace-nowrap";

/** Collapsible tree table: Group → business unit → division → department. */
export function StructureTable({ data, onSelect, selected }: {
  data: Structure; onSelect?: (n: OrgNode) => void; selected?: string | null;
}) {
  const [expanded, setExpanded] = useState<Set<string>>(() => keysTo(data.tree, "division"));
  useEffect(() => { setExpanded((prev) => (prev.size ? prev : keysTo(data.tree, "division"))); }, [data.tree]);
  const rows = visibleRows(data.tree, expanded);
  const showPositions = data.tree.approved_positions !== null;
  const showVacancies = data.tree.open_vacancies !== null;
  const ccy = data.currency ?? "";
  return (
    <div className="mt-3 bg-white border border-line rounded-lg overflow-x-auto">
      <div className="flex flex-wrap gap-2 px-3 py-2 border-b border-line text-sm">
        <span className="text-ink-2">Expand to:</span>
        {(["business_unit", "division", "department"] as const).map((l) => (
          <button key={l} type="button" className="underline" onClick={() => setExpanded(keysTo(data.tree, l))}>{LEVEL_LABEL[l]}</button>
        ))}
      </div>
      <table className="min-w-full text-sm">
        <caption className="sr-only">Organisation structure as at {data.as_at}</caption>
        <thead className="bg-surface-muted text-left">
          <tr>
            <th scope="col" className="px-3 py-2">Unit</th>
            <th scope="col" className={cell}>Headcount</th><th scope="col" className={cell}>FTE</th>
            {showPositions && <><th scope="col" className={cell}>Approved positions</th><th scope="col" className={cell}>Approved FTE</th><th scope="col" className={cell}>Vacant FTE</th></>}
            {showVacancies && <th scope="col" className={cell}>Open vacancies</th>}
            {data.cost_available && <th scope="col" className={cell}>Annual cost ({ccy})</th>}
            <th scope="col" className="px-3 py-2">SLT owner</th><th scope="col" className="px-3 py-2">ExCo owner</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ node: n, depth, expandable, expanded: open }) => {
            const key = nodeKey(n);
            return (
              <tr key={key} className={`border-t border-line ${selected === key ? "bg-brand-subtle" : ""}`}>
                <th scope="row" className="px-3 py-1.5 text-left font-normal whitespace-nowrap">
                  <span style={{ paddingLeft: `${depth * 1.25}rem` }} className="inline-flex items-center gap-1">
                    {expandable ? (
                      <button type="button" aria-expanded={open} aria-label={`Toggle ${n.name}`}
                        className="w-5 text-ink-2" onClick={() => setExpanded((s) => toggle(s, key))}>{open ? "▾" : "▸"}</button>
                    ) : <span className="w-5" aria-hidden />}
                    {onSelect && n.level !== "group" ? (
                      <button type="button" aria-pressed={selected === key} className="underline decoration-dotted text-left" onClick={() => onSelect(n)}>{n.name}</button>
                    ) : <span className={n.level === "group" ? "font-semibold" : ""}>{n.name}</span>}
                    <span className="text-ink-2 text-xs">{n.level === "group" ? "" : `${n.code} · ${LEVEL_LABEL[n.level]}`}</span>
                    {!n.is_active && <span className="text-xs text-danger">inactive</span>}
                  </span>
                </th>
                <td className={cell}>{num(n.headcount)}</td><td className={cell}>{num(n.fte, 2)}</td>
                {showPositions && <><td className={cell}>{num(n.approved_positions ?? 0)}</td><td className={cell}>{num(n.approved_fte ?? "0", 2)}</td><td className={cell}>{num(n.vacant_fte ?? "0", 2)}</td></>}
                {showVacancies && <td className={cell}>{num(n.open_vacancies ?? 0)}</td>}
                {data.cost_available && <td className={cell}>{n.cost === undefined ? "—" : money(n.cost, ccy)}</td>}
                <td className="px-3 py-1.5 whitespace-nowrap">{owners(n.slt_owners)}</td><td className="px-3 py-1.5 whitespace-nowrap">{owners(n.exco_owners)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function StructureNotes({ data }: { data: Structure }) {
  return (
    <div className="mt-2 text-sm text-ink-2 space-y-1">
      {!data.cost_available && data.cost_unavailable_reason && <p>Cost not shown: {data.cost_unavailable_reason}</p>}
      {data.cost_available && data.cost_skipped_employees > 0 && <p>{data.cost_skipped_employees} employee(s) could not be costed and are left out of cost.</p>}
      {data.notes.map((n) => <p key={n}>{n}</p>)}
      {data.skipped_changes?.map((s) => <p key={s.seq} className="text-danger">Change {s.seq} no longer applies and was skipped: {s.reason}</p>)}
    </div>
  );
}
