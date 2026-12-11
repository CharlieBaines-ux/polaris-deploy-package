import { useEffect, useState } from "react";
import { assignEmployeeId, cancelStarter, commenceStarter, fetchStarters, type StarterRow } from "../../api/client";
import { useAuth } from "../auth/AuthContext";
import { askReason, useAction } from "./useAction";

const field = "block border border-line rounded px-2 py-1 bg-white text-sm";
const btn = "rounded border border-line bg-white px-2 py-1 text-sm hover:bg-surface-muted disabled:opacity-50";

function Row({ s, canEdit, run, busy }: { s: StarterRow; canEdit: boolean; run: (f: () => Promise<unknown>) => void; busy: boolean }) {
  const [id, setId] = useState("");
  const [c, setC] = useState({ actual_start_date: s.expected_start_date, fte: "1.0", working_pattern: "full_time" });
  return (
    <tr className="border-t border-line align-top">
      <th scope="row" className="px-3 py-2 text-left font-medium">{s.candidate_name}<div className="text-xs font-normal text-ink-2">{s.starter_ref} · {s.offer_ref}</div></th>
      <td className="px-3 py-2">{s.position_id}</td><td className="px-3 py-2">{s.business_unit ?? "—"}</td><td className="px-3 py-2">{s.status}</td>
      <td className="px-3 py-2">{s.employee_id ?? "—"}</td><td className="px-3 py-2">{s.actual_start_date ?? s.expected_start_date}</td>
      <td className="px-3 py-2">
        {canEdit && s.status === "pending" && (
          <div className="flex flex-col gap-2">
            {!s.employee_id && (
              <form className="flex gap-1" onSubmit={(e) => { e.preventDefault(); run(() => assignEmployeeId(s.starter_ref, id)); }}>
                <input aria-label="Employee ID" required placeholder="Employee ID" className={field} value={id} onChange={(e) => setId(e.target.value.trim())} />
                <button className={btn} disabled={busy} aria-label={`Assign Employee ID to ${s.candidate_name}`}>Assign ID</button></form>)}
            {s.employee_id && (
              <form className="flex flex-wrap gap-1 items-end" onSubmit={(e) => { e.preventDefault(); run(() => commenceStarter(s.starter_ref, c)); }}>
                <input aria-label="Start date" type="date" required className={field} value={c.actual_start_date} onChange={(e) => setC({ ...c, actual_start_date: e.target.value })} />
                <input aria-label="FTE" required className={field + " w-16"} value={c.fte} onChange={(e) => setC({ ...c, fte: e.target.value })} />
                <select aria-label="Working pattern" className={field} value={c.working_pattern} onChange={(e) => setC({ ...c, working_pattern: e.target.value })}><option value="full_time">full time</option><option value="part_time">part time</option></select>
                <button className={btn} disabled={busy} aria-label={`Commence ${s.candidate_name}`}>Commence</button></form>)}
            <button className={btn + " self-start"} disabled={busy} aria-label={`Cancel starter ${s.candidate_name}`} onClick={() => { const r = askReason("Reason for cancelling this starter?"); if (r) run(() => cancelStarter(s.starter_ref, r)); }}>Cancel starter</button>
          </div>)}
      </td>
    </tr>
  );
}

export function StartersPage() {
  const { me } = useAuth();
  const canEdit = !!me?.permissions.includes("employee:edit");
  const [rows, setRows] = useState<StarterRow[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let ignore = false;
    fetchStarters().then((r) => { if (!ignore) { setRows(r); setLoadError(null); } })
      .catch(() => { if (!ignore) { setRows([]); setLoadError("Could not load starters."); } });
    return () => { ignore = true; };
  }, [tick]);
  const { error, busy, run } = useAction(() => setTick((n) => n + 1));
  return (
    <section>
      <h2 className="text-xl font-semibold">Starters</h2>
      <p className="mt-1 text-sm text-ink-2">An accepted offer creates a pending starter. HR assigns the Employee ID, then commencement creates the employee, occupies the approved position and loads the approved package.</p>
      {(error || loadError) && <p role="alert" className="mt-3 text-danger">{error ?? loadError}</p>}
      <div className="mt-4 overflow-x-auto bg-white border border-line rounded-lg">
        <table className="w-full text-sm">
          <caption className="sr-only">Starters</caption>
          <thead className="bg-surface-muted text-left text-ink-2"><tr>{["Starter", "Position", "Business unit", "Status", "Employee ID", "Start date", "Actions"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
          <tbody>
            {rows === null && <tr><td colSpan={7} className="px-3 py-6 text-center text-ink-2">Loading…</td></tr>}
            {rows?.length === 0 && <tr><td colSpan={7} className="px-3 py-6 text-center text-ink-2">No starters yet. They appear when an issued offer is marked accepted.</td></tr>}
            {rows?.map((s) => <Row key={s.starter_ref} s={s} canEdit={canEdit} run={run} busy={busy} />)}
          </tbody>
        </table>
      </div>
    </section>
  );
}
