import { useEffect, useState } from "react";
import { fetchPositions, fetchReconciliation, type PositionRow, type Reconciliation } from "../../api/client";
import { useAuth } from "../auth/AuthContext";

const today = () => new Date().toISOString().slice(0, 10);
const STATUSES = ["", "vacant", "part_filled", "occupied", "proposed", "frozen", "closed"];

export function PositionsPage() {
  const { me } = useAuth();
  const [asAt, setAsAt] = useState(today());
  const [status, setStatus] = useState("");
  const [rows, setRows] = useState<PositionRow[] | null>(null);
  const [rec, setRec] = useState<Reconciliation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const canReconcile = me?.permissions.includes("position:edit") ?? false;

  useEffect(() => {
    let off = false;
    setError(null);
    fetchPositions(asAt, status).then((d) => !off && setRows(d)).catch(() => !off && setError("Could not load positions."));
    if (canReconcile) fetchReconciliation(asAt).then((d) => !off && setRec(d)).catch(() => !off && setRec(null));
    return () => { off = true; };
  }, [asAt, status, canReconcile]);

  return (
    <section>
      <h1 className="text-2xl font-semibold">Positions &amp; Headcount</h1>
      <div className="mt-4 flex flex-wrap gap-4 items-end">
        <label className="text-sm">As at
          <input type="date" value={asAt} onChange={(e) => setAsAt(e.target.value || today())}
            className="mt-1 block border border-line rounded px-3 py-2 bg-white" />
        </label>
        <label className="text-sm">Status
          <select value={status} onChange={(e) => setStatus(e.target.value)}
            className="mt-1 block border border-line rounded px-3 py-2 bg-white">
            {STATUSES.map((s) => <option key={s} value={s}>{s || "All"}</option>)}
          </select>
        </label>
      </div>

      {rec && (
        <dl className="mt-4 grid grid-cols-2 md:grid-cols-5 gap-3 text-sm">
          {[["Approved positions", rec.approved_positions], ["Approved FTE", rec.approved_fte],
            ["Occupied FTE", rec.occupied_fte], ["Vacant FTE", rec.vacant_fte],
            ["Reconciliation issues", rec.mismatches.length + rec.over_occupied.length]].map(([k, v]) => (
            <div key={String(k)} className="bg-white border border-line rounded-lg p-3">
              <dt className="text-ink-2">{k}</dt><dd className="text-xl font-semibold">{v}</dd>
            </div>))}
        </dl>)}

      {error && <p role="alert" className="mt-4 text-danger">{error}</p>}
      {!error && !rows && <p className="mt-4 text-ink-2">Loading…</p>}
      {rows && (
        <div className="mt-4 overflow-x-auto bg-white border border-line rounded-lg">
          <table className="w-full text-sm">
            <caption className="sr-only">Positions as at {asAt}</caption>
            <thead className="bg-surface-muted text-left text-ink-2">
              <tr>{["Position", "Job title", "Grade", "BU / Division / Dept", "Status", "Approved FTE", "Occupied FTE", "Occupants"]
                .map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr>
            </thead>
            <tbody>
              {rows.length === 0 && <tr><td colSpan={8} className="px-3 py-6 text-center text-ink-2">No positions.</td></tr>}
              {rows.map((r) => (
                <tr key={r.position_id} className="border-t border-line">
                  <td className="px-3 py-2 font-medium">{r.position_id}</td>
                  <td className="px-3 py-2">{r.job_title}</td>
                  <td className="px-3 py-2">{r.grade}</td>
                  <td className="px-3 py-2">{r.business_unit} / {r.division} / {r.department}</td>
                  <td className="px-3 py-2">
                    <span className="capitalize">{r.effective_status.replace("_", " ")}</span>
                    {r.over_occupied && <span className="ml-2 text-danger font-medium">⚠ Over-occupied</span>}
                  </td>
                  <td className="px-3 py-2">{r.approved_fte}</td>
                  <td className="px-3 py-2">{r.occupied_fte}</td>
                  <td className="px-3 py-2">{r.occupants.join(", ") || "—"}</td>
                </tr>))}
            </tbody>
          </table>
        </div>)}
    </section>
  );
}
