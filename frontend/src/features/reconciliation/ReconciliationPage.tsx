import { useEffect, useMemo, useState } from "react";
import {
  ApiError, downloadReconciliationCsv, fetchPayrollReconciliation, type PayrollIssue, type PayrollReconciliation,
} from "../../api/client";
import { ImportCentre } from "../administration/ImportCentre";

const field = "mt-1 block border border-line rounded px-3 py-2 bg-white text-sm";
const SEVERITY_STYLE: Record<PayrollIssue["severity"], string> = {
  error: "text-danger", warning: "text-ink", info: "text-ink-2",
};
const LABEL: Record<string, string> = {
  missing_in_finance: "On HR register, no Finance cost", unknown_employee: "Finance id not on HR register",
  paid_before_start: "Costed before HR start date", paid_after_leaving: "Costed after HR leave date",
  currency_mismatch: "Currency differs from HR", base_pay_variance: "Base pay differs from HR",
  component_variance: "On-top cost differs from HR", no_hr_basis: "No HR amount or rule to compare",
  no_hr_cost_basis: "HR has no pay in force",
};
const lastMonth = () => { const d = new Date(); d.setDate(1); d.setMonth(d.getMonth() - 1); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`; };

function Tile({ label, value, tone }: { label: string; value: string | number; tone?: string }) {
  return (
    <div className="bg-white border border-line rounded-lg p-4">
      <div className="text-sm text-ink-2">{label}</div>
      <div className={`text-2xl font-semibold ${tone ?? ""}`}>{value}</div>
    </div>
  );
}

export function ReconciliationPage() {
  const [period, setPeriod] = useState(lastMonth());
  const [tolerance, setTolerance] = useState("0");
  const [run, setRun] = useState(0);
  const [ranTolerance, setRanTolerance] = useState("0");
  const [data, setData] = useState<PayrollReconciliation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [severity, setSeverity] = useState("all");
  const [code, setCode] = useState("all");

  useEffect(() => {
    if (run === 0) return;
    const ctl = new AbortController();
    setLoading(true); setError(null);
    fetchPayrollReconciliation(period, tolerance, ctl.signal)
      .then((d) => { if (!ctl.signal.aborted) { setData(d); setRanTolerance(tolerance); setCode("all"); setSeverity("all"); setLoading(false); } })
      .catch((e: unknown) => {
        if (ctl.signal.aborted) return;
        setData(null); setLoading(false);
        setError(e instanceof ApiError && e.status === 403 ? "Only HR and Finance can reconcile." : e instanceof Error ? e.message : "Could not load.");
      });
    return () => ctl.abort();
    // `run` is the explicit trigger; period/tolerance are read when it fires
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run]);

  const codes = useMemo(() => [...new Set(data?.issues.map((i) => i.code) ?? [])], [data]);
  const shown = (data?.issues ?? []).filter((i) => (severity === "all" || i.severity === severity) && (code === "all" || i.code === code));
  const totals = (m: Record<string, string>) => Object.entries(m).map(([c, v]) => `${c} ${Number(v).toLocaleString("en-GB", { maximumFractionDigits: 0 })}`).join(" · ") || "—";

  return (
    <section>
      <h2 className="text-xl font-semibold">Data reconciliation</h2>
      <p className="mt-1 text-sm text-ink-2 max-w-3xl">
        Load the HR records, Finance&rsquo;s monthly payroll costs (base pay plus on-top costs) and the monthly FX rates,
        then reconcile one month. Records are matched on employee id and every irregularity is listed.
      </p>

      <h2 className="mt-6 text-lg font-semibold">1 · Load files</h2>
      <ImportCentre embedded />

      <h2 className="mt-8 text-lg font-semibold">2 · Reconcile a month</h2>
      <form className="mt-2 flex flex-wrap gap-4 items-end" onSubmit={(e) => { e.preventDefault(); setRun((n) => n + 1); }}>
        <label className="text-sm">Month<input type="month" required value={period} onChange={(e) => setPeriod(e.target.value)} className={field} /></label>
        <label className="text-sm">Tolerance (% of HR amount)
          <input type="number" min="0" max="1000" step="0.1" value={tolerance} onChange={(e) => setTolerance(e.target.value)} className={`${field} w-32`} />
        </label>
        <button disabled={loading || !period} className="bg-brand hover:bg-brand-hover text-white rounded px-4 py-2 disabled:opacity-60">Reconcile</button>
        {data && !loading && <button type="button" className="rounded border border-line bg-white px-3 py-2 text-sm hover:bg-surface-muted"
          onClick={() => downloadReconciliationCsv(data.period, ranTolerance).catch((e: unknown) => setError(e instanceof Error ? e.message : "Download failed."))}>
          Download issues (CSV)</button>}
      </form>
      <p className="mt-1 text-xs text-ink-2">Tolerance 0 flags any difference beyond 0.01 of rounding. No acceptable threshold has been agreed, so none is assumed.</p>

      {error && <p role="alert" className="mt-4 text-danger">{error}</p>}
      <p className="mt-4 text-ink-2" role="status">{loading ? "Reconciling…" : data ? `Reconciliation for ${data.period} complete: ${data.summary.errors} errors, ${data.summary.warnings} warnings.` : ""}</p>
      {data && !loading && (
        <div className="mt-4">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <Tile label="Matched on employee id" value={data.summary.matched} />
            <Tile label="HR only (no Finance cost)" value={data.summary.hr_only} tone={data.summary.hr_only ? "text-danger" : ""} />
            <Tile label="Finance only (unknown id)" value={data.summary.finance_only} tone={data.summary.finance_only ? "text-danger" : ""} />
            <Tile label="Issues" value={`${data.summary.errors} errors · ${data.summary.warnings} warnings`} />
          </div>
          <p className="mt-3 text-sm">HR monthly cost (matched): {totals(data.summary.hr_total)} · Finance (matched): {totals(data.summary.finance_total)}</p>
          {data.fx_gaps.length > 0 && (
            <p role="alert" className="mt-2 text-sm text-danger">
              No monthly average FX rate to USD for {data.fx_gaps.join(", ")} in {data.period}. Load the month&rsquo;s FX rates before converting these costs.
            </p>)}
          {data.summary.finance_records === 0 && <p className="mt-2 text-sm text-ink-2">No Finance payroll costs are loaded for {data.period}.</p>}

          <div className="mt-4 flex flex-wrap gap-4">
            <label className="text-sm">Severity<select className={field} value={severity} onChange={(e) => setSeverity(e.target.value)}>
              <option value="all">All</option><option value="error">Errors</option><option value="warning">Warnings</option><option value="info">Info</option></select></label>
            <label className="text-sm">Type<select className={field} value={code} onChange={(e) => setCode(e.target.value)}>
              <option value="all">All</option>{codes.map((c) => <option key={c} value={c}>{LABEL[c] ?? c}</option>)}</select></label>
          </div>
          <div className="mt-3 overflow-x-auto bg-white border border-line rounded-lg">
            <table className="w-full text-sm">
              <caption className="sr-only">Reconciliation issues for {data.period}</caption>
              <thead className="text-left text-ink-2"><tr>
                {["Severity", "Issue", "Employee", "Field", "HR", "Finance", "Variance"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}
              </tr></thead>
              <tbody>
                {shown.slice(0, 500).map((i, n) => (
                  <tr key={n} className="border-t border-line align-top">
                    <td className={`px-3 py-2 font-medium ${SEVERITY_STYLE[i.severity]}`}>{i.severity}</td>
                    <td className="px-3 py-2"><div>{LABEL[i.code] ?? i.code}</div><div className="text-xs text-ink-2">{i.message}</div></td>
                    <td className="px-3 py-2">{i.employee_id}</td>
                    <td className="px-3 py-2">{i.field ?? "—"}</td>
                    <td className="px-3 py-2">{i.hr_value ?? "—"}{i.hr_value && i.currency ? ` ${i.currency}` : ""}</td>
                    <td className="px-3 py-2">{i.finance_value ?? "—"}</td>
                    <td className="px-3 py-2">{i.variance ?? "—"}</td>
                  </tr>))}
                {shown.length === 0 && <tr><td colSpan={7} className="px-3 py-4 text-ink-2">No issues for this filter.</td></tr>}
              </tbody>
            </table>
          </div>
          {shown.length > 500 && <p className="mt-2 text-sm text-ink-2">Showing the first 500 of {shown.length}. Download the CSV for all.</p>}
        </div>)}
    </section>
  );
}
