import type { ScenarioResult } from "./api";

const fmt = (v: string | null | undefined, ccy: string, signed = false) => {
  if (v === null || v === undefined) return "—";
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  try { return new Intl.NumberFormat("en-GB", { style: "currency", currency: ccy, maximumFractionDigits: 0, signDisplay: signed ? "exceptZero" : "auto" }).format(n); }
  catch { return `${n.toFixed(0)} ${ccy}`; }
};
const tone = (v: string | null) => (v && Number(v) > 0 ? "text-danger" : v && Number(v) < 0 ? "text-success" : "");

function Tile({ label, value, sub, cls }: { label: string; value: string; sub?: string; cls?: string }) {
  return (
    <div className="bg-white border border-line rounded-lg p-4">
      <div className="text-sm text-ink-2">{label}</div>{cls === "text-danger" && <span className="sr-only">cost increase</span>}{cls === "text-success" && <span className="sr-only">cost decrease</span>}
      <div className={`text-xl font-semibold ${cls ?? ""}`}>{value}</div>
      {sub && <div className="text-xs text-ink-2 mt-1">{sub}</div>}
    </div>
  );
}

export function ScenarioResults({ r }: { r: ScenarioResult }) {
  const c = r.currency;
  const s = r.summary;
  return (
    <section className="mt-6" aria-labelledby="results-h">
      <h2 id="results-h" className="text-lg font-semibold">Results · v{r.version} · baseline as at {r.baseline_as_at}</h2>
      <div className="mt-3 grid grid-cols-2 lg:grid-cols-4 gap-3">
        <Tile label="Annualised impact" value={fmt(s.annualised_impact, c, true)} cls={tone(s.annualised_impact)} sub="recurring run-rate change × 12" />
        <Tile label="Impact over horizon" value={fmt(s.period_impact, c, true)} cls={tone(s.period_impact)} sub={`incl. one-off costs ${fmt(s.one_off_total, c)}`} />
        <Tile label="Headcount at end" value={`${s.baseline_headcount_end} → ${s.scenario_headcount_end}`}
          sub={`FTE ${Number(s.baseline_fte_end).toFixed(1)} → ${Number(s.scenario_fte_end).toFixed(1)}`} />
        <Tile label="Scenario vs budget" value={s.budget_variance === null ? "No approved budget" : fmt(s.budget_variance, c, true)}
          cls={tone(s.budget_variance)} sub={s.budget_total === null ? "for these months" : `budget ${fmt(s.budget_total, c)}`} />
      </div>

      <div className="mt-4 overflow-x-auto bg-white border border-line rounded-lg">
        <table className="w-full text-sm">
          <caption className="sr-only">Monthly baseline and scenario cost in {c}</caption>
          <thead className="text-left text-ink-2"><tr>
            {["Month", "Headcount", "FTE", "Employee cost", "External cost", "One-off", "Scenario total", "Baseline total", "Change", "Budget", "vs budget (excl. one-off)"]
              .map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium whitespace-nowrap">{h}</th>)}
          </tr></thead>
          <tbody>
            {r.periods.map((p) => (
              <tr key={p.period} className="border-t border-line">
                <th scope="row" className="px-3 py-2 font-medium text-left">{p.period}</th>
                <td className="px-3 py-2">{p.scenario.headcount}{p.scenario.headcount !== p.baseline.headcount && <span className="text-ink-2"> ({p.baseline.headcount})</span>}</td>
                <td className="px-3 py-2">{Number(p.scenario.fte).toFixed(1)}</td>
                <td className="px-3 py-2">{fmt(p.scenario.employee_cost, c)}</td>
                <td className="px-3 py-2">{fmt(p.scenario.external_cost, c)}</td>
                <td className="px-3 py-2">{Number(p.scenario.one_off) ? fmt(p.scenario.one_off, c) : "—"}</td>
                <td className="px-3 py-2">{fmt(p.scenario.total, c)}</td>
                <td className="px-3 py-2">{fmt(p.baseline.total, c)}</td>
                <td className={`px-3 py-2 ${tone(p.delta_total)}`}>{fmt(p.delta_total, c, true)}</td>
                <td className="px-3 py-2">{fmt(p.budget, c)}</td>
                <td className={`px-3 py-2 ${tone(p.budget_variance)}`}>{fmt(p.budget_variance, c, true)}</td>
              </tr>))}
          </tbody>
        </table>
      </div>

      <h3 className="mt-5 font-semibold">Annual run-rate by business unit (last month × 12)</h3>
      <div className="mt-2 overflow-x-auto bg-white border border-line rounded-lg">
        <table className="w-full text-sm">
          <caption className="sr-only">Annual run-rate by business unit in {c}</caption>
          <thead className="text-left text-ink-2"><tr>
            {["Business unit", "Baseline", "Scenario", "Change"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}
          </tr></thead>
          <tbody>
            {r.by_business_unit.map((b) => {
              const d = (Number(b.scenario_annual) - Number(b.baseline_annual)).toFixed(2);
              return (
                <tr key={b.business_unit} className="border-t border-line">
                  <th scope="row" className="px-3 py-2 font-medium text-left">{b.business_unit || "(unassigned)"}</th>
                  <td className="px-3 py-2">{fmt(b.baseline_annual, c)}</td>
                  <td className="px-3 py-2">{fmt(b.scenario_annual, c)}</td>
                  <td className={`px-3 py-2 ${tone(d)}`}>{fmt(d, c, true)}</td>
                </tr>);
            })}
          </tbody>
        </table>
      </div>

      {r.warnings.length > 0 && (
        <details className="mt-4 text-sm">
          <summary className="cursor-pointer">{r.warning_count ?? r.warnings.length} warning{(r.warning_count ?? r.warnings.length) === 1 ? "" : "s"}</summary>
          <ul className="mt-2 list-disc pl-5">{r.warnings.slice(0, 200).map((w, i) => <li key={`${i}-${w}`}>{w}</li>)}</ul>
          {(r.warning_count ?? r.warnings.length) > 200 && <p className="mt-1 text-ink-2">Showing 200 of {r.warning_count ?? r.warnings.length}.</p>}
        </details>)}
      <ul className="mt-3 text-xs text-ink-2 list-disc pl-5">
        {r.notes.map((n, i) => <li key={`n${i}`}>{n}</li>)}
        {r.fx_notes.map((n, i) => <li key={`f${i}`}>FX: {n}</li>)}
      </ul>
    </section>
  );
}
