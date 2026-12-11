import { useEffect, useState } from "react";
import { ApiError, fetchCostCurrencies, fetchCostSummary, type CostSummary } from "../../api/client";

const today = () => new Date().toISOString().slice(0, 10);
const GROUPS = ["business_unit", "division", "department", "country", "legal_entity", "cost_centre"];
const fmt = (v: string, ccy: string) =>
  new Intl.NumberFormat("en-GB", { style: "currency", currency: ccy, maximumFractionDigits: 0 }).format(Number(v));

export function StaffCostsView() {
  const [asAt, setAsAt] = useState(today());
  const [groupBy, setGroupBy] = useState("business_unit");
  const [currency, setCurrency] = useState("USD");
  const [currencies, setCurrencies] = useState<string[]>(["USD"]);
  const [data, setData] = useState<CostSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => { fetchCostCurrencies().then((c) => { setCurrencies(c.allowed); setCurrency(c.default); }).catch(() => {}); }, []);
  useEffect(() => {
    let off = false;
    setError(null);
    fetchCostSummary(asAt, groupBy, currency)
      .then((d) => !off && setData(d))
      .catch((e: unknown) => { if (!off) { setData(null); setError(e instanceof ApiError ? e.message : "Could not load costs."); } });
    return () => { off = true; };
  }, [asAt, groupBy, currency]);

  return (
    <section>
      <h2 className="text-xl font-semibold">Staff costs</h2>
      <p className="mt-1 text-sm text-ink-2">Fully loaded annual employment cost (actual, FTE-adjusted). Source payroll currency is retained; figures here are converted for reporting only.</p>
      <div className="mt-4 flex flex-wrap gap-4 items-end">
        <label className="text-sm">As at
          <input type="date" value={asAt} onChange={(e) => setAsAt(e.target.value || today())} className="mt-1 block border border-line rounded px-3 py-2 bg-white" /></label>
        <label className="text-sm">Group by
          <select value={groupBy} onChange={(e) => setGroupBy(e.target.value)} className="mt-1 block border border-line rounded px-3 py-2 bg-white">
            {GROUPS.map((g) => <option key={g} value={g}>{g.replace("_", " ")}</option>)}</select></label>
        <label className="text-sm">Reporting currency
          <select value={currency} onChange={(e) => setCurrency(e.target.value)} className="mt-1 block border border-line rounded px-3 py-2 bg-white">
            {currencies.map((c) => <option key={c}>{c}</option>)}</select></label>
      </div>

      {error && <p role="alert" className="mt-4 text-danger">{error}</p>}
      {!error && !data && <p className="mt-4 text-ink-2">Loading…</p>}
      {data && (
        <>
          <p className="mt-4 text-lg">Total: <strong>{fmt(data.grand_total_actual_cost, data.reporting_currency)}</strong></p>
          <div className="mt-2 overflow-x-auto bg-white border border-line rounded-lg">
            <table className="w-full text-sm">
              <caption className="sr-only">Staff cost by {groupBy} in {data.reporting_currency}</caption>
              <thead className="bg-surface-muted text-left text-ink-2"><tr>
                {["Group", "Headcount", "FTE", `Actual cost (${data.reporting_currency})`, "Source currencies (payroll)"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
              <tbody>
                {data.groups.length === 0 && <tr><td colSpan={5} className="px-3 py-6 text-center text-ink-2">No employees in force on this date.</td></tr>}
                {data.groups.map((g) => (
                  <tr key={g.group} className="border-t border-line">
                    <td className="px-3 py-2 font-medium">{g.group}</td><td className="px-3 py-2">{g.headcount}</td>
                    <td className="px-3 py-2">{Number(g.fte).toFixed(2)}</td>
                    <td className="px-3 py-2">{fmt(g.total_actual_cost, data.reporting_currency)}</td>
                    <td className="px-3 py-2">{Object.entries(g.original_by_currency).map(([c, v]) => fmt(v, c)).join(" · ")}</td>
                  </tr>))}
              </tbody>
            </table>
          </div>
          {data.warnings.length > 0 && (
            <details className="mt-3 text-sm text-warning"><summary>{data.warnings.length} calculation warning(s)</summary>
              <ul className="list-disc pl-5 mt-1">{data.warnings.slice(0, 50).map((w, i) => <li key={i}>{w}</li>)}</ul></details>)}
          {data.skipped.length > 0 && <p className="mt-2 text-sm text-warning">{data.skipped.length} employee(s) skipped (no compensation in force).</p>}
        </>)}
    </section>
  );
}
