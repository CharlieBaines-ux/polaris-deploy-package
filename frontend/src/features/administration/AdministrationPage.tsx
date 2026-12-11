import { useEffect, useState } from "react";
import { fetchOverview, type Overview } from "../../api/client";
import { ImportCentre } from "./ImportCentre";

const today = () => new Date().toISOString().slice(0, 10);

function Bars({ title, rows }: { title: string; rows: { code: string; headcount: number }[] }) {
  const max = Math.max(1, ...rows.map((r) => r.headcount));
  return (
    <div className="bg-white border border-line rounded-lg p-4">
      <h3 className="font-medium">{title}</h3>
      <table className="mt-2 w-full text-sm">
        <caption className="sr-only">Headcount by {title}</caption>
        <tbody>
          {rows.map((r) => (
            <tr key={r.code}>
              <th scope="row" className="w-28 py-1 pr-2 text-left font-normal text-ink-2">{r.code}</th>
              <td className="py-1"><div className="h-3 rounded bg-brand" style={{ width: `${(r.headcount / max) * 100}%` }} aria-hidden="true" /></td>
              <td className="py-1 pl-2 text-right tabular-nums">{r.headcount}</td>
            </tr>))}
        </tbody>
      </table>
    </div>);
}

export function AdministrationPage() {
  const [asAt, setAsAt] = useState(today());
  const [o, setO] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let off = false;
    setError(null);
    fetchOverview(asAt).then((d) => !off && setO(d)).catch(() => !off && setError("Overview is available to administrators and HR."));
    return () => { off = true; };
  }, [asAt]);

  const stat = (label: string, value: string | number, warn = false) => (
    <div className="bg-white border border-line rounded-lg p-3">
      <dt className="text-ink-2 text-sm">{label}</dt>
      <dd className={`text-xl font-semibold tabular-nums ${warn ? "text-warning" : ""}`}>{warn ? "▲ " : ""}{value}</dd>
    </div>);

  return (
    <div className="space-y-8">
      <section>
        <h2 className="text-xl font-semibold">Administration · Overview</h2>
        <label className="mt-3 block text-sm w-48">As at
          <input type="date" value={asAt} onChange={(e) => setAsAt(e.target.value || today())} className="mt-1 block border border-line rounded px-3 py-2 bg-white" /></label>
        {error && <p role="alert" className="mt-3 text-danger">{error}</p>}
        {o && (
          <>
            <dl className="mt-4 grid grid-cols-2 md:grid-cols-4 gap-3">
              {stat("Headcount", o.headcount)}{stat("FTE", o.fte)}
              {stat("Approved positions", o.positions.approved)}{stat("Vacant positions", o.positions.vacant_positions)}
              {stat("Employee records (all time)", o.total_employee_records)}
              {stat("Notice / Leavers / Starters", `${o.lifecycle_status_all_time.notice ?? 0} / ${o.lifecycle_status_all_time.leaver ?? 0} / ${o.lifecycle_status_all_time.starter ?? 0}`)}
              {stat("Pending approvals", o.pending_approvals)}{stat("Users", o.users)}
              {stat("No compensation in force", o.data_quality.employees_without_compensation, o.data_quality.employees_without_compensation > 0)}
              {stat("Position ↔ employee mismatches", o.data_quality.position_employee_mismatches, o.data_quality.position_employee_mismatches > 0)}
              {stat("Over-occupied positions", o.positions.over_occupied, o.positions.over_occupied > 0)}
              {stat("Audit chain", o.audit_chain_intact ? `Intact · ${o.audit_events} events` : "BROKEN", !o.audit_chain_intact)}
            </dl>
            <div className="mt-4 grid md:grid-cols-3 gap-4">
              <Bars title="Business unit" rows={o.by_business_unit} />
              <Bars title="Country" rows={o.by_country} />
              <Bars title="Legal entity" rows={o.by_legal_entity} />
            </div>
          </>)}
      </section>
      <ImportCentre embedded />
    </div>
  );
}
