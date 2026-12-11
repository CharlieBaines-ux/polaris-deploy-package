import { money, num } from "../../components/metrics";
import { CostTableView, type CostRow, type CostTable, type Projection, type YearEndForecast } from "../../components/Projection";
import { ChartCard } from "./charts/ChartCard";

const WARN = "var(--color-warning)";
const OK = "var(--viz-1)";
const pretty = (s: string) => (s === "employee_cost" ? "Salary (employee cost)" : s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()));

/** Over or under budget as a small pill. Over budget is the warning colour; the arrow carries the meaning without colour. */
export function Pill({ variance, pct }: { variance: number; pct: string | null }) {
  const over = variance > 0;
  const text = pct === null ? "" : ` ${Math.abs(Number(pct)).toFixed(1)}%`;
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ${over ? "bg-[#fbeedd] text-warning" : "bg-[#e3f3ea] text-success"}`}>
      <span aria-hidden>{over ? "▲" : "▼"}</span>{over ? "Over" : "Under"} budget{text}
    </span>
  );
}

/** A value against a budget on one scale: the budget is a tick, the value a bar that turns warning-coloured past it. */
export function Meter({ value, budget, base, height = "h-3" }: { value: number; budget: number; base?: number; height?: string }) {
  const max = Math.max(value, budget, 1);
  const pct = (n: number) => `${Math.min(100, Math.max(0, (n / max) * 100))}%`;
  const color = value > budget ? WARN : OK;
  return (
    <div className={`viz-root relative ${height} w-full rounded bg-surface-muted`} role="img" aria-label={`${num(value)} against a budget of ${num(budget)}`}>
      <div className="absolute inset-y-0 left-0 rounded" style={{ width: pct(value), background: color, opacity: base === undefined ? 1 : 0.35 }} />
      {base !== undefined && <div className="absolute inset-y-0 left-0 rounded" style={{ width: pct(base), background: color }} />}
      <div className="absolute -inset-y-1 w-0.5 bg-ink" style={{ left: pct(budget) }} aria-hidden />
    </div>
  );
}

function Gauge({ title, value, budget, currency, variance, pct, note }: {
  title: string; value: string; budget: string | null; currency: string; variance: string | null; pct: string | null; note?: string;
}) {
  const v = Number(value), b = budget === null ? null : Number(budget);
  return (
    <div className="bg-white border border-line rounded-lg p-4 min-w-0">
      <p className="text-sm text-ink-2">{title}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{money(value, currency)}</p>
      <div className="mt-3">{b !== null && Number.isFinite(b) ? <Meter value={v} budget={b} /> : <p className="text-xs text-ink-2">No approved budget to compare with.</p>}</div>
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-ink-2">
        <span>{b !== null ? <>Budget <span className="font-medium text-ink tabular-nums">{money(budget!, currency)}</span></> : ""}</span>
        {variance !== null && <Pill variance={Number(variance)} pct={pct} />}
      </div>
      {note && <p className="mt-2 text-xs text-ink-2">{note}</p>}
    </div>
  );
}

export interface FinanceBlock {
  currency: string; ytd_budget: string; ytd_actual: string; ytd_variance: string; ytd_variance_pct: string | null;
  projection?: Projection; year_end_forecast?: YearEndForecast; cost_table?: CostTable;
}

/** Three gauges - where spend is, where it is heading at the current run rate, and where the forecast lands. */
export function FinanceHero({ f }: { f: FinanceBlock }) {
  const p = f.projection?.available ? f.projection : null;
  const y = f.year_end_forecast?.available ? f.year_end_forecast : null;
  return (
    <>
      <div className="mt-2 grid gap-3 grid-cols-1 md:grid-cols-3">
        <Gauge title="Spend to date vs budget" value={f.ytd_actual} budget={f.ytd_budget} currency={f.currency} variance={f.ytd_variance} pct={f.ytd_variance_pct}
          note="Actual against the budget for the months so far." />
        {p && <Gauge title={`Projected year end (${p.year_end_period})`} value={p.projected_fy_end} budget={p.full_year_budget} currency={f.currency}
          variance={p.projected_variance} pct={p.projected_variance_pct}
          note={`Run rate ${money(p.monthly_run_rate, f.currency)} a month × ${p.months_remaining} more.`} />}
        {y && <Gauge title={`Forecast year end (${y.year_end_period})`} value={y.forecast_fy_end} budget={y.full_year_budget} currency={f.currency}
          variance={y.forecast_variance} pct={y.forecast_variance_pct} note={`${y.forecast_ref}: actuals to date + forecast.`} />}
      </div>
      {f.projection && !f.projection.available && <p role="status" className="mt-2 text-xs text-ink-2">Projection unavailable: {f.projection.reason}</p>}
      {f.year_end_forecast && !f.year_end_forecast.available && <p role="status" className="mt-2 text-xs text-ink-2">Forecast year end unavailable: {f.year_end_forecast.reason}</p>}
      {y && y.months_without_forecast > 0 && <p className="mt-2 text-xs text-warning">The forecast stops {y.months_without_forecast} month(s) short of the year end, so that figure is understated.</p>}
      <p className="mt-2 text-xs text-ink-2">The black tick on each bar is the budget; a bar that passes it is over budget. Projection is a straight line from the latest three months and ignores seasonality, hires and leavers.</p>
    </>
  );
}

function CostRowView({ r, currency, strong }: { r: CostRow; currency: string; strong?: boolean }) {
  const proj = Number(r.projected_fy_cost), bud = Number(r.full_year_budget), ytd = Number(r.ytd_actual);
  return (
    <li className={`grid gap-x-4 gap-y-1 py-2 md:grid-cols-[11rem_1fr_13rem] items-center ${strong ? "border-t border-line font-semibold" : ""}`}>
      <span className="min-w-0 truncate">{r.category === "total" ? "Total" : pretty(r.category)}</span>
      <Meter value={proj} budget={bud} base={ytd} height={strong ? "h-4" : "h-3"} />
      <span className="flex flex-wrap items-center justify-between gap-2 text-sm">
        <span className="tabular-nums">{money(r.projected_fy_cost, currency)}<span className="text-xs font-normal text-ink-2"> of {money(r.full_year_budget, currency)}</span></span>
        {r.projected_variance !== null && <Pill variance={Number(r.projected_variance)} pct={r.projected_variance_pct} />}
      </span>
    </li>
  );
}

/** Projected full-year cost per cost line against its budget: darker part is spent so far, lighter part is the projection. */
export function CostBreakdown({ t, currency }: { t: CostTable | null | undefined; currency: string }) {
  if (!t) return null;
  return (
    <ChartCard className="mt-3" title="Where the money goes" subtitle={`Projected cost to ${t.year_end_period} against budget. Dark = spent so far, light = projected.`}
      chart={<ul aria-label="Projected cost against budget by cost line">{t.rows.map((r) => <CostRowView key={r.category} r={r} currency={currency} />)}{t.rows.length > 1 && <CostRowView r={t.total} currency={currency} strong />}</ul>}
      table={<CostTableView t={t} currency={currency} />} />
  );
}
