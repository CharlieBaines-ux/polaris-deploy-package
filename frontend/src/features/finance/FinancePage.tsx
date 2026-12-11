import { useEffect, useState, type ReactNode } from "react";
import { CostTableView, ProjectionTiles, YearEndForecastTiles } from "../../components/Projection";
import {
  cancelBudget, createBudget, createForecast, createYear, fetchBudgets, fetchCostCurrencies, fetchForecast, fetchForecasts,
  fetchRef, fetchVariance, fetchYears, submitBudget, type RefItem, type BudgetRow, type FinYear, type ForecastDetail, type ForecastRow, type Variance,
} from "../../api/client";
import { useAuth } from "../auth/AuthContext";
import { useAction } from "../recruitment/useAction";
import { activeCount, CATEGORIES, CHILD, DIMS, filterParams, setValues, toggleValue, type Dim, type Filters } from "./drill";
import { MultiSelect } from "./MultiSelect";

const field = "mt-1 block border border-line rounded px-3 py-2 bg-white text-sm";
const btn = "rounded border border-line bg-white px-2 py-1 text-sm hover:bg-surface-muted disabled:opacity-50";
const money = (v: string, ccy: string) => {
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  try { return new Intl.NumberFormat("en-GB", { style: "currency", currency: ccy, maximumFractionDigits: 0 }).format(n); } catch { return `${n.toFixed(0)} ${ccy}`; }
};
const Th = ({ children }: { children: ReactNode }) => <th scope="col" className="px-3 py-2 font-medium">{children}</th>;
const pct = (v: string | null) => (v === null ? "—" : `${v}%`);

function VarianceSection({ year, currencies, defaultCcy }: { year: string; currencies: string[]; defaultCcy: string }) {
  const [groupBy, setGroupBy] = useState<Dim>("business_unit");
  const [filters, setFilters] = useState<Filters>({});
  const [refs, setRefs] = useState<Record<string, RefItem[]>>({});
  const [picked, setCurrency] = useState("");
  const currency = picked || defaultCcy;
  const [data, setData] = useState<Variance | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    DIMS.forEach(({ slug }) => { if (slug) fetchRef(slug).then((r) => setRefs((p) => ({ ...p, [slug]: r }))).catch(() => undefined); });
  }, []);
  const filterKey = JSON.stringify(filters);
  useEffect(() => {
    const ctl = new AbortController();
    setLoading(true); setError(null); setData(null);
    fetchVariance(year, groupBy, currency, filterParams(filters), ctl.signal).then((d) => { if (!ctl.signal.aborted) { setData(d); setLoading(false); } })
      .catch((e: unknown) => { if (ctl.signal.aborted) return; setData(null); setLoading(false); setError(e instanceof Error ? e.message : "Could not load."); });
    return () => ctl.abort();
  }, [year, groupBy, currency, filterKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const options = (dim: Dim, slug?: string) => {
    if (!slug) return CATEGORIES.map((c) => ({ value: c, label: c.replace("_", " ") }));
    let list = (refs[slug] ?? []).filter((r) => r.is_active || filters[dim]?.includes(r.code));
    // narrow child lists to the chosen parents so an impossible combination cannot be picked
    if (dim === "division" && filters.business_unit?.length) list = list.filter((r) => r.parent_code && filters.business_unit!.includes(r.parent_code));
    if (dim === "department" && filters.division?.length) list = list.filter((r) => r.parent_code && filters.division!.includes(r.parent_code));
    return list.map((r) => ({ value: r.code, label: r.name === r.code ? r.code : `${r.code} · ${r.name}` }));
  };
  const labelOf = (d: Dim) => DIMS.find((x) => x.dim === d)!.label;
  const child = CHILD[groupBy];
  const sum = (a: string[]) => a.reduce((s, v) => s + Number(v), 0);
  const rowPct = (v: number, b: number) => (b ? `${((v / b) * 100).toFixed(2)}%` : "—");
  return (
    <section className="mt-6" aria-label="Budget versus actual">
      <h2 className="text-lg font-semibold">Budget vs actual · {year}</h2>
      <div className="mt-2 flex flex-wrap gap-4 items-end">
        <label className="text-sm">Group by<select className={field} value={groupBy} onChange={(e) => setGroupBy(e.target.value as Dim)}>
          {DIMS.map((g) => <option key={g.dim} value={g.dim}>{g.label}</option>)}</select></label>
        <label className="text-sm">Reporting currency<select className={field} value={currency} onChange={(e) => setCurrency(e.target.value)}>
          {currencies.map((c) => <option key={c}>{c}</option>)}</select></label>
      </div>
      <div className="mt-3 flex flex-wrap items-start gap-2" role="group" aria-label="Filters">
        {DIMS.map(({ dim, label, slug }) => (
          <MultiSelect key={dim} label={label} options={options(dim, slug)} selected={filters[dim] ?? []}
            onChange={(codes) => setFilters((f) => {
              let next = setValues(f, dim, codes);
              if (dim === "business_unit") next = setValues(setValues(next, "division", []), "department", []);  // children reset with their parent
              if (dim === "division") next = setValues(next, "department", []);
              return next;
            })} />))}
      </div>
      {activeCount(filters) > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-2 text-sm" aria-label="Active filters">
          <span className="text-ink-2">Filtered to:</span>
          {(Object.entries(filters) as [Dim, string[]][]).flatMap(([dim, codes]) => codes.map((c) => (
            <span key={`${dim}:${c}`} className="inline-flex items-center rounded-full bg-brand-subtle px-2 py-0.5">
              {labelOf(dim)}: <strong className="ml-1">{c}</strong>
              <button type="button" aria-label={`Remove ${labelOf(dim)} ${c}`} className="ml-1" onClick={() => setFilters((f) => toggleValue(f, dim, c))}>×</button>
            </span>)))}
          <button type="button" className="underline text-ink-2" onClick={() => setFilters({})}>Clear all</button>
        </div>)}
      {child && <p className="mt-2 text-sm"><button type="button" className="underline" onClick={() => setGroupBy(child)}>Drill down: group by {labelOf(child).toLowerCase()} ▸</button></p>}
      {error && <p role="alert" className="mt-3 text-danger">{error}</p>}
      {loading && <p role="status" className="mt-3 text-ink-2">Loading…</p>}
      {data && (
        <div aria-busy={loading} className={loading ? "opacity-50" : ""}>
          <p className="mt-2 text-sm text-ink-2">{data.budget_ref ? `Approved budget ${data.budget_ref}` : "No approved budget for this year yet"}; converted at rates as at {data.rate_date}. Variance = actual − budget. Click a row to add it to the filters.</p>
          {!data.forecast_available && <p className="mt-1 text-sm text-warning">Forecast is split only by business unit and category, so it is left out for this grouping or filter.</p>}
          <div className="mt-2 overflow-x-auto bg-white border border-line rounded-lg">
            <table className="w-full text-sm">
              <caption className="sr-only">Budget, actual and forecast by {labelOf(groupBy)}</caption>
              <thead className="bg-surface-muted text-left text-ink-2"><tr><Th>{labelOf(groupBy)}</Th><Th>Budget</Th><Th>Actual</Th><Th>Latest forecast</Th><Th>Variance</Th><Th>Variance %</Th></tr></thead>
              <tbody>
                {data.groups.length === 0 && <tr><td colSpan={6} className="px-3 py-6 text-center text-ink-2">No budget, actual or forecast data yet.</td></tr>}
                {data.groups.map((g) => { const b = sum(g.budget), a = sum(g.actual); return (
                  <tr key={g.group} className="border-t border-line"><th scope="row" className="px-3 py-2 text-left font-medium">
                      <button type="button" className="underline" aria-pressed={!!filters[groupBy]?.includes(g.group)}
                        aria-label={`${filters[groupBy]?.includes(g.group) ? "Remove" : "Add"} ${g.group} ${filters[groupBy]?.includes(g.group) ? "from" : "to"} filters`}
                        onClick={() => setFilters((f) => toggleValue(f, groupBy, g.group))}>{g.group}</button></th>
                    <td className="px-3 py-2">{money(String(b), data.currency)}</td><td className="px-3 py-2">{money(String(a), data.currency)}</td>
                    <td className="px-3 py-2">{data.forecast_available ? money(String(sum(g.forecast)), data.currency) : "—"}</td>
                    <td className="px-3 py-2">{money(String(sum(g.variance)), data.currency)}</td><td className="px-3 py-2">{rowPct(sum(g.variance), b)}</td></tr>); })}
                <tr className="border-t border-line font-semibold"><th scope="row" className="px-3 py-2 text-left">Total</th>
                  <td className="px-3 py-2">{money(data.totals.budget, data.currency)}</td><td className="px-3 py-2">{money(data.totals.actual, data.currency)}</td>
                  <td className="px-3 py-2">{data.forecast_available ? money(data.totals.forecast, data.currency) : "—"}</td><td className="px-3 py-2">{money(data.totals.variance, data.currency)}</td><td className="px-3 py-2">{pct(data.totals.variance_pct)}</td></tr>
              </tbody>
            </table>
          </div>
          <ProjectionTiles p={data.projection} currency={data.currency} />
          <YearEndForecastTiles y={data.year_end_forecast} currency={data.currency} />
          <CostTableView t={data.cost_table} currency={data.currency} groupLabel={labelOf(groupBy)} isCategory={groupBy === "category"} />
          {data.fx_notes.length > 0 && <details className="mt-2 text-sm text-ink-2"><summary>Rates used</summary><ul className="list-disc pl-5">{data.fx_notes.map((n) => <li key={n}>{n}</li>)}</ul></details>}
        </div>)}
    </section>
  );
}

function ForecastSection({ canEdit, currencies, defaultCcy }: { canEdit: boolean; currencies: string[]; defaultCcy: string }) {
  const [list, setList] = useState<ForecastRow[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [detail, setDetail] = useState<ForecastDetail | null>(null);
  const [tick, setTick] = useState(0);
  const now = new Date();
  const [f, setF] = useState({ start: `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`, horizon: "12", currency: "", pct: "", from: "" });
  const { error, busy, run } = useAction(() => setTick((n) => n + 1));
  useEffect(() => { let ig = false; fetchForecasts().then((r) => { if (!ig) { setList(r); setListError(null); } }).catch(() => { if (!ig) setListError("Could not load forecasts."); }); return () => { ig = true; }; }, [tick]);
  useEffect(() => {
    if (!sel) { setDetail(null); return; }
    const ctl = new AbortController();
    setDetail(null); setDetailError(null);
    fetchForecast(sel, ctl.signal).then((d) => { if (!ctl.signal.aborted) setDetail(d); }).catch(() => { if (!ctl.signal.aborted) setDetailError("Could not load that forecast."); });
    return () => ctl.abort();
  }, [sel]);
  const num = (v: string) => Number(v);
  return (
    <section className="mt-8" aria-label="Forecast">
      <h2 className="text-lg font-semibold">Workforce forecast</h2>
      <p className="text-sm text-ink-2">Built from active employees, pending starters, approved vacancies (with a target start and approved cost) and external commitments. Nothing is estimated where a basis is missing; those items are listed as warnings.</p>
      {canEdit && (
        <form aria-label="Generate a forecast" className="mt-3 bg-white border border-line rounded-lg p-4 flex flex-wrap gap-3 items-end"
          onSubmit={(e) => { e.preventDefault(); run(async () => { const d = await createForecast({ start: f.start, horizon_months: Number(f.horizon), currency: f.currency || defaultCcy,
            assumptions: f.pct ? { salary_increase_pct: f.pct, salary_increase_from: f.from } : {} }); setSel(d.forecast_ref); }); }}>
          <label className="text-sm">First month<input required pattern="\d{4}-(0[1-9]|1[0-2])" placeholder="YYYY-MM" className={field} value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} /></label>
          <label className="text-sm">Months (12–24)<input required type="number" min={12} max={24} className={field + " w-24"} value={f.horizon} onChange={(e) => setF({ ...f, horizon: e.target.value })} /></label>
          <label className="text-sm">Currency<select className={field} value={f.currency || defaultCcy} onChange={(e) => setF({ ...f, currency: e.target.value })}>{currencies.map((c) => <option key={c}>{c}</option>)}</select></label>
          <label className="text-sm">Salary increase %<input className={field + " w-24"} inputMode="decimal" pattern="-?\d+(\.\d+)?" title="A number, e.g. 3.5" value={f.pct} onChange={(e) => setF({ ...f, pct: e.target.value })} /></label>
          {f.pct && <label className="text-sm">From month<input required pattern="\d{4}-(0[1-9]|1[0-2])" placeholder="YYYY-MM" className={field} value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} /></label>}
          <button className={btn + " h-10"} disabled={busy}>Generate forecast</button>
        </form>)}
      <p role="alert" className="mt-2 text-danger">{error ?? listError ?? detailError}</p>
      <ul className="mt-3 flex flex-wrap gap-2">
        {list?.map((r) => <li key={r.forecast_ref}><button className={btn + (sel === r.forecast_ref ? " bg-brand-subtle" : "")} aria-pressed={sel === r.forecast_ref} onClick={() => setSel(r.forecast_ref)}>{r.forecast_ref} · {r.start_period} · {r.horizon_months}m · {r.currency}</button></li>)}
        {list?.length === 0 && !listError && <li className="text-sm text-ink-2">No forecasts yet.</li>}
      </ul>
      {detail && sel === detail.forecast_ref && (
        <div className="mt-3">
          {detail.warnings.length > 0 && <details className="mb-2 text-sm text-warning"><summary>{detail.warnings.length} item(s) not costed</summary><ul className="list-disc pl-5">{detail.warnings.slice(0, 50).map((w) => <li key={w}>{w}</li>)}{detail.warnings.length > 50 && <li>…and {detail.warnings.length - 50} more</li>}</ul></details>}
          <div className="overflow-x-auto bg-white border border-line rounded-lg">
            <table className="w-full text-sm">
              <caption className="sr-only">Monthly forecast {detail.forecast_ref}</caption>
              <thead className="bg-surface-muted text-left text-ink-2"><tr><Th>Month</Th><Th>Headcount</Th><Th>Planned hires</Th><Th>Employee cost</Th><Th>External</Th><Th>Total</Th></tr></thead>
              <tbody>{detail.periods.map((p, i) => { const e = num(detail.totals.employee_cost?.[i] ?? "0"), x = num(detail.totals.external_cost?.[i] ?? "0"); /* a category with no rows is genuinely zero for that month */ return (
                <tr key={p} className="border-t border-line"><th scope="row" className="px-3 py-2 text-left font-medium">{p}</th><td className="px-3 py-2">{detail.headcount[i]}</td><td className="px-3 py-2">{detail.planned_headcount[i]}</td>
                  <td className="px-3 py-2">{money(String(e), detail.currency)}</td><td className="px-3 py-2">{money(String(x), detail.currency)}</td><td className="px-3 py-2">{money(String(e + x), detail.currency)}</td></tr>); })}</tbody>
            </table>
          </div>
        </div>)}
    </section>
  );
}

export function FinancePage() {
  const { me } = useAuth();
  const canEdit = !!me?.permissions.includes("budget:edit");
  const [years, setYears] = useState<FinYear[] | null>(null);
  const [year, setYear] = useState<string | null>(null);
  const [budgets, setBudgets] = useState<BudgetRow[]>([]);
  const [currencies, setCurrencies] = useState<string[]>([]);
  const [defaultCcy, setDefaultCcy] = useState("");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [ny, setNy] = useState({ label: "", start: "" });
  const { error, busy, run } = useAction(() => setTick((n) => n + 1));
  useEffect(() => { fetchCostCurrencies().then((c) => { setCurrencies(c.allowed); setDefaultCcy(c.default); }).catch(() => setLoadError("Could not load reporting currencies.")); }, []);
  useEffect(() => {
    let ig = false;
    fetchYears().then((y) => { if (ig) return; setYears(y); setLoadError(null); setYear((cur) => cur ?? y[0]?.label ?? null); })
      .catch(() => { if (!ig) setLoadError("Could not load financial years."); });
    return () => { ig = true; };
  }, [tick]);
  useEffect(() => {
    if (!year) return;
    let ig = false;
    setBudgets([]);
    fetchBudgets(year).then((b) => { if (!ig) { setBudgets(b); setLoadError(null); } }).catch(() => { if (!ig) setLoadError("Could not load budgets."); });
    return () => { ig = true; };
  }, [year, tick]);
  return (
    <section>
      <h1 className="text-2xl font-semibold">Budgets &amp; Forecasts</h1>
      <p className="mt-1 text-sm text-ink-2">The financial year and its budget versions are set by Finance. Load budget lines and actual costs from Administration → Import centre.</p>
      <p role="alert" className="mt-3 text-danger">{error ?? loadError}</p>
      <p role="status" className="mt-2 text-sm text-success">{note}</p>
      {canEdit && (
        <form aria-label="Define a financial year" className="mt-3 bg-white border border-line rounded-lg p-4 flex flex-wrap gap-3 items-end"
          onSubmit={(e) => { e.preventDefault(); setNote(null); run(async () => { await createYear(ny.label.trim(), ny.start); setYear(ny.label.trim()); setNy({ label: "", start: "" }); setNote("Financial year defined."); }); }}>
          <label className="text-sm">Year label<input required className={field} value={ny.label} onChange={(e) => setNy({ ...ny, label: e.target.value })} /></label>
          <label className="text-sm">First day (a 1st of the month)<input required type="date" className={field} value={ny.start} onChange={(e) => setNy({ ...ny, start: e.target.value })} /></label>
          <button className={btn + " h-10"} disabled={busy}>Define year</button>
        </form>)}
      {years?.length === 0 && <p className="mt-4 text-ink-2">No financial year is defined yet.</p>}
      {years && years.length > 0 && (
        <div className="mt-4 flex flex-wrap items-end gap-4">
          <label className="text-sm">Financial year<select className={field} value={year ?? ""} onChange={(e) => setYear(e.target.value)}>
            {years.map((y) => <option key={y.label} value={y.label}>{y.label}{y.periods.length ? ` (${y.periods[0]} to ${y.periods[y.periods.length - 1]})` : ""}</option>)}</select></label>
          {canEdit && year && <button className={btn + " h-10"} disabled={busy} onClick={() => { setNote(null); run(async () => { const b = await createBudget(year); setNote(`Draft ${b.budget_ref} created. Add lines from the Import centre.`); }); }}>New budget version</button>}
        </div>)}
      {year && (
        <div className="mt-3 overflow-x-auto bg-white border border-line rounded-lg">
          <table className="w-full text-sm">
            <caption className="sr-only">Budget versions for {year}</caption>
            <thead className="bg-surface-muted text-left text-ink-2"><tr><Th>Budget</Th><Th>Version</Th><Th>Status</Th><Th>Lines</Th><Th>Approved</Th><Th>Actions</Th></tr></thead>
            <tbody>
              {budgets.length === 0 && <tr><td colSpan={6} className="px-3 py-6 text-center text-ink-2">No budget versions for this year.</td></tr>}
              {budgets.map((b) => (
                <tr key={b.budget_ref} className="border-t border-line">
                  <th scope="row" className="px-3 py-2 text-left font-medium">{b.budget_ref}</th><td className="px-3 py-2">v{b.version}</td>
                  <td className="px-3 py-2">{b.status.replace("_", " ")}</td><td className="px-3 py-2">{b.lines}</td><td className="px-3 py-2">{b.approved_at?.slice(0, 10) ?? "—"}</td>
                  <td className="px-3 py-2">{canEdit && b.status === "draft" && <div className="flex gap-1">
                    <button className={btn} disabled={busy || b.lines === 0} aria-label={`Submit ${b.budget_ref} for approval`} onClick={() => { setNote(null); run(async () => { await submitBudget(b.budget_ref); setNote(`${b.budget_ref} submitted for approval.`); }); }}>Submit</button>
                    <button className={btn} disabled={busy} aria-label={`Cancel ${b.budget_ref}`} onClick={() => { setNote(null); run(async () => { await cancelBudget(b.budget_ref); setNote(`${b.budget_ref} cancelled.`); }); }}>Cancel</button></div>}</td>
                </tr>))}
            </tbody>
          </table>
        </div>)}
      {year && defaultCcy && <VarianceSection key={year} year={year} currencies={currencies} defaultCcy={defaultCcy} />}
      {defaultCcy && <ForecastSection canEdit={canEdit} currencies={currencies} defaultCcy={defaultCcy} />}
    </section>
  );
}
