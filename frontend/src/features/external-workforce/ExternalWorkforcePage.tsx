import { useEffect, useState } from "react";
import { fetchEngagements, fetchExternalAlerts, type Engagement, type ExternalAlert } from "../../api/client";

const today = () => new Date().toISOString().slice(0, 10);
const SEVERITY: Record<string, string> = { high: "text-danger", medium: "text-warning", low: "text-ink-2" };
const MARK: Record<string, string> = { high: "▲ High", medium: "◆ Medium", low: "● Low" }; // not colour alone

export function ExternalWorkforcePage() {
  const [asAt, setAsAt] = useState(today());
  const [rows, setRows] = useState<Engagement[] | null>(null);
  const [alerts, setAlerts] = useState<ExternalAlert[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let off = false;
    setError(null);
    fetchEngagements(asAt).then((d) => !off && setRows(d)).catch(() => !off && setError("Could not load engagements."));
    fetchExternalAlerts(asAt).then((d) => !off && setAlerts(d)).catch(() => !off && setAlerts([]));
    return () => { off = true; };
  }, [asAt]);

  return (
    <section>
      <h1 className="text-2xl font-semibold">External Workforce</h1>
      <label className="mt-4 block text-sm w-48">As at
        <input type="date" value={asAt} onChange={(e) => setAsAt(e.target.value || today())} className="mt-1 block border border-line rounded px-3 py-2 bg-white" />
      </label>

      {alerts.length > 0 && (
        <div className="mt-4 bg-white border border-line rounded-lg p-4">
          <h2 className="font-medium">Alerts ({alerts.length})</h2>
          <ul className="mt-2 space-y-1 text-sm">
            {alerts.slice(0, 15).map((a, i) => (
              <li key={i}><span className={`font-medium ${SEVERITY[a.severity]}`}>{MARK[a.severity]}</span> · {a.reference} — {a.message}</li>))}
          </ul>
        </div>)}

      {error && <p role="alert" className="mt-4 text-danger">{error}</p>}
      {!error && !rows && <p className="mt-4 text-ink-2">Loading…</p>}
      {rows && (
        <div className="mt-4 overflow-x-auto bg-white border border-line rounded-lg">
          <table className="w-full text-sm">
            <caption className="sr-only">External engagements as at {asAt}</caption>
            <thead className="bg-surface-muted text-left text-ink-2"><tr>
              {["Engagement", "Type", "Party", "Status", "Ends", "Allocated", "Utilisation", "Contract value", "To commence"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
            <tbody>
              {rows.length === 0 && <tr><td colSpan={9} className="px-3 py-6 text-center text-ink-2">No engagements.</td></tr>}
              {rows.map((e) => (
                <tr key={e.engagement_id} className="border-t border-line align-top">
                  <td className="px-3 py-2 font-medium">{e.engagement_id}</td>
                  <td className="px-3 py-2">{e.engagement_type.replace(/_/g, " ")}</td>
                  <td className="px-3 py-2">{e.contractor?.name ?? e.provider?.name ?? "—"}</td>
                  <td className="px-3 py-2 capitalize">{e.status.replace("_", " ")}</td>
                  <td className="px-3 py-2">{e.end_date ?? "—"}</td>
                  <td className="px-3 py-2">{e.allocation_total}%</td>
                  <td className="px-3 py-2">{e.utilisation ? `${(Number(e.utilisation) * 100).toFixed(0)}%` : "—"}</td>
                  <td className="px-3 py-2">{e.total_contract_value ? `${e.total_contract_value} ${e.currency_code}` : "—"}</td>
                  <td className="px-3 py-2">{e.commencement_blockers.length ? e.commencement_blockers.join("; ") : "—"}</td>
                </tr>))}
            </tbody>
          </table>
        </div>)}
    </section>
  );
}
