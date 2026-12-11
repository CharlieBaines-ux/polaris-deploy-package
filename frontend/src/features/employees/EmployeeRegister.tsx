import { useEffect, useState } from "react";
import { ApiError, fetchEmployees, type EmployeePage } from "../../api/client";
import { useAuth } from "../auth/AuthContext";
import { StaffCostsView } from "../staff-costs/StaffCostsPage";

const PAGE = 25;
const today = () => new Date().toISOString().slice(0, 10);

export function EmployeeRegister() {
  const { me } = useAuth();
  const canList = me?.permissions.includes("employee:view") ?? false;
  const canCost = me?.permissions.includes("compensation:view") ?? false;
  const [view, setView] = useState<"register" | "costs">(canList ? "register" : "costs");
  const tab = (id: "register" | "costs", text: string) => (
    <button type="button" role="tab" aria-selected={view === id} onClick={() => setView(id)}
      className={`px-4 py-2 text-sm border-b-2 ${view === id ? "border-brand font-medium" : "border-transparent text-ink-2"}`}>{text}</button>);
  return (
    <section>
      <h1 className="text-2xl font-semibold">Employees</h1>
      {canList && canCost && <div role="tablist" aria-label="Register view" className="mt-3 flex gap-2 border-b border-line">
        {tab("register", "Employees")}{tab("costs", "Staff costs")}</div>}
      <div className="mt-2">{view === "costs" && canCost ? <StaffCostsView /> : <RegisterTable />}</div>
    </section>
  );
}

function RegisterTable() {
  const { me } = useAuth();
  const [asAt, setAsAt] = useState(today());
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<EmployeePage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const showPay = me?.permissions.includes("compensation:view") ?? false;

  useEffect(() => {
    let cancelled = false;
    setLoading(true); setError(null);
    const t = setTimeout(() => {
      fetchEmployees({ asAt, q, offset, limit: PAGE })
        .then((d) => !cancelled && setData(d))
        .catch((e: unknown) => !cancelled && setError(
          e instanceof ApiError && e.status === 403 ? "You do not have permission to view employees." : "Could not load employees."))
        .finally(() => !cancelled && setLoading(false));
    }, 250);
    return () => { cancelled = true; clearTimeout(t); };
  }, [asAt, q, offset]);

  return (
    <div>
      <div className="mt-4 flex flex-wrap gap-4 items-end">
        <label className="text-sm">As at
          <input type="date" value={asAt} onChange={(e) => { setAsAt(e.target.value || today()); setOffset(0); }}
            className="mt-1 block border border-line rounded px-3 py-2 bg-white" />
        </label>
        <label className="text-sm">Search
          <input value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} placeholder="Employee ID or job title"
            className="mt-1 block border border-line rounded px-3 py-2 w-64 bg-white" />
        </label>
      </div>

      {error && <p role="alert" className="mt-4 text-danger">{error}</p>}
      {!error && loading && !data && <p className="mt-4 text-ink-2">Loading…</p>}
      {!error && data && (
        <>
          <div className="mt-4 overflow-x-auto bg-white border border-line rounded-lg">
            <table className="w-full text-sm">
              <caption className="sr-only">Employees as at {asAt}</caption>
              <thead className="bg-surface-muted text-left text-ink-2">
                <tr>{["ID", "Job title", "Grade", "BU / Division / Dept", "Entity", "Country", "FTE", "Status", "Manager", "SLT", "ExCo", ...(showPay ? ["Base salary"] : [])]
                  .map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr>
              </thead>
              <tbody>
                {data.items.length === 0 && (
                  <tr><td colSpan={showPay ? 12 : 11} className="px-3 py-6 text-center text-ink-2">No employees match.</td></tr>)}
                {data.items.map((e) => (
                  <tr key={e.employee_id} className="border-t border-line">
                    <td className="px-3 py-2 font-medium">{e.employee_id}</td>
                    <td className="px-3 py-2">{e.job_title}</td>
                    <td className="px-3 py-2">{e.grade}</td>
                    <td className="px-3 py-2">{e.business_unit} / {e.division} / {e.department}</td>
                    <td className="px-3 py-2">{e.legal_entity}</td>
                    <td className="px-3 py-2">{e.country}</td>
                    <td className="px-3 py-2">{e.fte}</td>
                    <td className="px-3 py-2 capitalize">{e.lifecycle_status}</td>
                    <td className="px-3 py-2">{e.manager_id ?? "—"}</td><td className="px-3 py-2">{e.slt_member_id ?? "—"}</td><td className="px-3 py-2">{e.exco_id ?? "—"}</td>
                    {showPay && <td className="px-3 py-2">{e.salary ? `${e.salary.base_salary} ${e.salary.currency_code}` : "—"}</td>}
                  </tr>))}
              </tbody>
            </table>
          </div>
          <div className="mt-3 flex items-center gap-3 text-sm text-ink-2">
            <span>{data.total} total</span>
            <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))} className="underline disabled:opacity-40 text-brand">Previous</button>
            <button disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)} className="underline disabled:opacity-40 text-brand">Next</button>
          </div>
        </>)}
    </div>
  );
}
