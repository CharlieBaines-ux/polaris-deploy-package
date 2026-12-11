import { useEffect, useState } from "react";
import { api, ApiError } from "../../api/client";

interface Alert { type: string; severity: string; reference: string; message: string; date: string | null; business_unit: string | null; detail_type?: string }
interface AlertsData { as_at: string; alerts: Alert[]; total: number; truncated: boolean; counts: Record<string, number> }

const LABEL: Record<string, string> = {
  approval_awaiting: "Approvals awaiting you", position_over_occupied: "Positions over approved FTE", position_vacant: "Vacant approved positions",
  position_no_manager: "Positions without a manager", offer_exception: "Offer exceptions", planned_starter: "Planned starters",
  expected_leaver: "Expected leavers", external: "External workforce",
};
const tone = (s: string) => (s === "high" ? "text-danger" : s === "medium" ? "text-warning" : "text-ink-2");

export function AlertsPage() {
  const [type, setType] = useState("");
  const [data, setData] = useState<AlertsData | null>(null);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const ctl = new AbortController();
    setError(null);
    api<AlertsData>(`/alerts${type ? `?type=${type}` : ""}`, { signal: ctl.signal })
      .then((r) => { if (!ctl.signal.aborted) { setData(r); setCounts(r.counts); } })
      .catch((e: unknown) => { if (!ctl.signal.aborted) { setData(null); setError(e instanceof ApiError ? e.message : "Could not load alerts."); } });
    return () => ctl.abort();
  }, [type]);

  return (
    <section>
      <h1 className="text-2xl font-semibold">Alerts</h1>
      <p className="mt-1 text-sm text-ink-2">Raised from the records you can see. A breached rule is marked high; nothing here uses a threshold that was not already in the data.</p>
      <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="Filter by alert type">
        <button type="button" aria-pressed={type === ""} onClick={() => setType("")}
          className={`rounded-full border px-3 py-1 text-sm ${type === "" ? "bg-brand text-white border-brand" : "bg-white border-line"}`}>All</button>
        {Object.entries(counts).map(([k, n]) => (
          <button key={k} type="button" aria-pressed={type === k} onClick={() => setType(k)}
            className={`rounded-full border px-3 py-1 text-sm ${type === k ? "bg-brand text-white border-brand" : "bg-white border-line"}`}>{LABEL[k] ?? k} · {n}</button>))}
      </div>
      {error && <p role="alert" className="mt-4 text-danger">{error}</p>}
      {data && (
        <div className="mt-4 overflow-x-auto bg-white border border-line rounded-lg">
          <table className="w-full text-sm">
            <caption className="sr-only">Alerts</caption>
            <thead className="bg-surface-muted text-left text-ink-2"><tr>
              {["Severity", "Type", "Reference", "Message", "Date", "Unit"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
            <tbody>
              {data.alerts.length === 0 && <tr><td colSpan={6} className="px-3 py-6 text-center text-ink-2">No alerts.</td></tr>}
              {data.alerts.map((a, i) => (
                <tr key={`${a.type}-${a.reference}-${i}`} className="border-t border-line">
                  <td className={`px-3 py-2 font-medium ${tone(a.severity)}`}>{a.severity}</td>
                  <td className="px-3 py-2">{LABEL[a.type] ?? a.type}</td><td className="px-3 py-2">{a.reference}</td>
                  <td className="px-3 py-2">{a.message}</td><td className="px-3 py-2">{a.date ?? "—"}</td><td className="px-3 py-2">{a.business_unit ?? "—"}</td></tr>))}
            </tbody>
          </table>
          {data.truncated && <p className="px-3 py-2 text-xs text-ink-2">Showing {data.alerts.length} of {data.total}.</p>}
        </div>)}
    </section>
  );
}
