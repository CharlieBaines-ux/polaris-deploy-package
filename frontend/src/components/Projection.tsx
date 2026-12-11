import { money, num, Tile, TileGrid } from "./metrics";

export type Projection = { available: false; reason: string } | {
  available: true; basis_periods: string[]; monthly_run_rate: string; year_end_period: string; months_remaining: number;
  projected_fy_end: string; full_year_budget: string | null; projected_variance: string | null; projected_variance_pct: string | null;
};

/** Current run rate and projected financial-year end, shown beside the year-to-date tiles. */
export function ProjectionTiles({ p, currency }: { p: Projection | null | undefined; currency: string }) {
  if (!p) return null;
  if (!p.available) return <p role="status" className="mt-3 text-sm text-ink-2">Run rate and projected year end unavailable: {p.reason}</p>;
  const basis = p.basis_periods.length === 1 ? p.basis_periods[0] : `${p.basis_periods[0]} to ${p.basis_periods[p.basis_periods.length - 1]}`;
  const over = p.projected_variance !== null && Number(p.projected_variance) > 0;
  const pct = p.projected_variance_pct === null ? "" : ` (${Number(p.projected_variance_pct) > 0 ? "+" : ""}${p.projected_variance_pct}%)`;
  return (
    <div className="mt-3">
      <TileGrid>
        <Tile label="Current run rate (per month)" value={money(p.monthly_run_rate, currency)} note={`average of ${basis}`} />
        <Tile label={`Projected financial year end (${p.year_end_period})`} value={money(p.projected_fy_end, currency)}
          note={`actuals to date + run rate × ${p.months_remaining} remaining month${p.months_remaining === 1 ? "" : "s"}`} />
        <Tile label="Projected variance vs full-year budget" tone={over ? "warn" : undefined}
          value={p.projected_variance === null ? "—" : `${money(p.projected_variance, currency)}${pct}`}
          note={p.full_year_budget === null ? "no approved budget yet" : `full-year budget ${money(p.full_year_budget, currency)}`} />
      </TileGrid>
      <p className="mt-1 text-xs text-ink-2">A straight-line projection of recent actuals; it does not allow for seasonality, hires or leavers. See the forecast for a modelled view.</p>
    </div>
  );
}

export type YearEndForecast = { available: false; reason: string } | {
  available: true; forecast_ref: string; year_end_period: string; actuals_to_date: string; forecast_remaining: string; forecast_fy_end: string;
  months_remaining: number; months_without_forecast: number; full_year_budget: string | null;
  forecast_variance: string | null; forecast_variance_pct: string | null;
};

/** Estimated variance at the end of the financial year: actuals to date + the latest forecast for the rest, against full-year budget. */
export function YearEndForecastTiles({ y, currency }: { y: YearEndForecast | null | undefined; currency: string }) {
  if (!y) return null;
  if (!y.available) return <p role="status" className="mt-3 text-sm text-ink-2">Forecast year end unavailable: {y.reason}</p>;
  const over = y.forecast_variance !== null && Number(y.forecast_variance) > 0;
  const pct = y.forecast_variance_pct === null ? "" : ` (${Number(y.forecast_variance_pct) > 0 ? "+" : ""}${y.forecast_variance_pct}%)`;
  return (
    <div className="mt-3">
      <TileGrid>
        <Tile label="Forecast, rest of year" value={money(y.forecast_remaining, currency)} note={`${y.forecast_ref} · ${y.months_remaining} month${y.months_remaining === 1 ? "" : "s"} remaining`} />
        <Tile label={`Forecast financial year end (${y.year_end_period})`} value={money(y.forecast_fy_end, currency)} note={`actuals to date ${money(y.actuals_to_date, currency)} + forecast`} />
        <Tile label="Full-year budget" value={y.full_year_budget === null ? "—" : money(y.full_year_budget, currency)} note={y.full_year_budget === null ? "no approved budget yet" : undefined} />
        <Tile label="Estimated year-end variance (forecast − budget)" tone={over ? "warn" : undefined}
          value={y.forecast_variance === null ? "—" : `${money(y.forecast_variance, currency)}${pct}`} note={over ? "over budget" : y.forecast_variance === null ? undefined : "within budget"} />
      </TileGrid>
      {y.months_without_forecast > 0 && <p className="mt-1 text-xs text-warning">The forecast does not cover {y.months_without_forecast} of the remaining months, so the year end is understated. Run a longer forecast.</p>}
    </div>
  );
}

export type CostRow = {
  category: string; full_year_budget: string; ytd_budget: string; ytd_actual: string; ytd_variance: string; ytd_variance_pct: string | null;
  monthly_run_rate: string; projected_fy_cost: string; projected_variance: string | null; projected_variance_pct: string | null;
};
export type CostTable = { year_end_period: string; rows: CostRow[]; total: CostRow };

const th = "px-3 py-2 font-medium";
const td = "px-3 py-2";
const pretty = (s: string) => s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
const signedPct = (v: string | null) => (v === null ? "" : ` (${Number(v) > 0 ? "+" : ""}${num(v, 1)}%)`);

/** Budget, year to date, projected full-year cost at the current run rate (to the financial year end) and the variances. */
export function CostTableView({ t, currency, groupLabel = "Cost", isCategory = true }: { t: CostTable | null | undefined; currency: string; groupLabel?: string; isCategory?: boolean }) {
  if (!t) return null;
  const line = (r: CostRow, strong = false) => (
    <tr key={r.category} className={`border-t border-line ${strong ? "font-semibold bg-surface-muted" : ""}`}>
      <th scope="row" className={`${td} text-left ${strong ? "" : "font-medium"}`}>{r.category === "total" ? "Total" : isCategory ? (r.category === "employee_cost" ? "Salary (employee cost)" : pretty(r.category)) : r.category}</th>
      <td className={td}>{money(r.full_year_budget, currency)}</td><td className={td}>{money(r.ytd_budget, currency)}</td>
      <td className={td}>{money(r.ytd_actual, currency)}</td>
      <td className={td}>{money(r.ytd_variance, currency)}{signedPct(r.ytd_variance_pct)}</td>
      <td className={td}>{money(r.monthly_run_rate, currency)}</td>
      <td className={td}>{money(r.projected_fy_cost, currency)}</td>
      <td className={td}>{r.projected_variance === null ? "—" : `${money(r.projected_variance, currency)}${signedPct(r.projected_variance_pct)}`}</td>
    </tr>
  );
  return (
    <div className="mt-3 bg-white border border-line rounded-lg overflow-x-auto">
      <table className="w-full text-sm">
        <caption className="text-left px-3 pt-3 font-medium">Budget, year to date and projected cost to the financial year end ({t.year_end_period}) at the current run rate</caption>
        <thead className="text-left text-ink-2"><tr>{[groupLabel, "Full-year budget", "Budget year to date", "Actual year to date", "Variance year to date", "Run rate per month", "Projected full-year cost", "Projected variance vs budget"].map((h) => <th key={h} scope="col" className={th}>{h}</th>)}</tr></thead>
        <tbody>{t.rows.map((r) => line(r))}{line(t.total, true)}</tbody>
      </table>
      <p className="px-3 pb-3 text-xs text-ink-2">Variance is actual (or projected) minus budget: positive means over budget. Projection = actuals to date + the average of the latest three months × the months left in the financial year.</p>
    </div>
  );
}
