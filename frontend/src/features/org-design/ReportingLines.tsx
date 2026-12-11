import { useEffect, useMemo, useState } from "react";
import { ApiError } from "../../api/client";
import { fetchReportingLines, type Person, type ReportingLines as Lines, type OrgNode } from "./api";
import { LEVEL_LABEL } from "./model";

const MAX_DEPTH = 12;  // guard against a manager loop in the data

function Branch({ id, byId, reports, depth }: { id: string; byId: Map<string, Person>; reports: Map<string, string[]>; depth: number }) {
  const p = byId.get(id);
  if (!p) return null;
  const kids = depth < MAX_DEPTH ? reports.get(id) ?? [] : [];
  return (
    <li className="mt-1">
      <span className="font-medium">{p.employee_id}</span> · {p.job_title} <span className="text-ink-2">({p.grade}, {p.department}{p.direct_reports ? `, ${p.direct_reports} direct` : ""})</span>
      {!p.manager_in_unit && p.manager_id && <span className="text-ink-2"> · reports to {p.manager_id} outside this unit</span>}
      {kids.length > 0 && <ul className="ml-5 border-l border-line pl-3">{kids.map((k) => <Branch key={k} id={k} byId={byId} reports={reports} depth={depth + 1} />)}</ul>}
    </li>
  );
}

export function ReportingLines({ node, asAt, onClose }: { node: OrgNode; asAt: string; onClose: () => void }) {
  const [data, setData] = useState<Lines | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    setData(null); setError(null);
    fetchReportingLines(node.level, node.code, asAt)
      .then((d) => { if (live) setData(d); })
      .catch((e: unknown) => { if (live) setError(e instanceof ApiError ? e.message : "Could not load reporting lines."); });
    return () => { live = false; };
  }, [node.level, node.code, asAt]);
  const tree = useMemo(() => {
    if (!data) return null;
    const byId = new Map(data.people.map((p) => [p.employee_id, p]));
    const reports = new Map<string, string[]>();
    for (const p of data.people) if (p.manager_in_unit && p.manager_id) reports.set(p.manager_id, [...(reports.get(p.manager_id) ?? []), p.employee_id]);
    return { byId, reports };
  }, [data]);
  return (
    <section className="mt-4 bg-white border border-line rounded-lg p-4" aria-labelledby="rl-h">
      <div className="flex items-baseline gap-3">
        <h2 id="rl-h" className="text-lg font-semibold">Reporting lines · {node.name}</h2>
        <span className="text-sm text-ink-2">{LEVEL_LABEL[node.level]} {node.code}</span>
        <button type="button" className="ml-auto text-sm underline" onClick={onClose}>Close</button>
      </div>
      {error && <p role="alert" className="mt-2 text-danger">{error}</p>}
      {!data && !error && <p role="status" className="mt-2 text-ink-2">Loading…</p>}
      {data && tree && (data.total === 0 ? <p className="mt-2 text-ink-2">No one sits in this unit on this date.</p> : <>
        <p className="mt-1 text-sm text-ink-2">{data.total} people. Top of each line: people whose manager is outside this unit or not recorded.{data.truncated ? " Only the first part of the list is shown." : ""}</p>
        <ul className="mt-2 text-sm">{data.roots.map((r) => <Branch key={r} id={r} byId={tree.byId} reports={tree.reports} depth={0} />)}</ul>
      </>)}
    </section>
  );
}
