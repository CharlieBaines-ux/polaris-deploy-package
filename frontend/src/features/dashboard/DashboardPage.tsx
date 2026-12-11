import { useEffect, useState } from "react";
import { ApiError, fetchDashboard, fetchVariance, type DashboardData, type Variance } from "../../api/client";
import { money, num, Section, Tile, Unavailable } from "../../components/metrics";
import { BarChart } from "./charts/BarChart";
import { ChartCard, Segmented } from "./charts/ChartCard";
import { LineChart } from "./charts/LineChart";
import { SegmentBar } from "./charts/SegmentBar";
import { useAuth } from "../auth/AuthContext";
import { choices, fetchUnits, type ScorecardUnit } from "../scorecards/api";
import { ScorecardPage } from "../scorecards/ScorecardPage";
import { DashboardFilters, type FilterState } from "./DashboardFilters";
import { CostBreakdown, FinanceHero } from "./FinanceVisual";

const pad = (n: number) => String(n).padStart(2, "0");
const today = () => { const d = new Date(); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; };
function initial(): FilterState {
  const t = today();
  return { as_at: t, period_from: `${t.slice(0, 4)}-01-01`, business_unit: "", division: "", department: "",
    legal_entity: "", country: "", cost_centre: "", slt: "", exco: "", currency: "USD" };
}

type Dim = keyof DashboardData["workforce"]["breakdowns"];
const DIMS: { value: Dim; label: string; filter?: keyof FilterState }[] = [
  { value: "business_unit", label: "Business unit", filter: "business_unit" }, { value: "division", label: "Division", filter: "division" },
  { value: "department", label: "Department", filter: "department" }, { value: "country", label: "Country", filter: "country" },
  { value: "legal_entity", label: "Entity", filter: "legal_entity" }, { value: "grade", label: "Grade" },
];

function Workforce({ d, filters, onFilter }: { d: DashboardData; filters: FilterState; onFilter: (patch: Partial<FilterState>) => void }) {
  const m = d.movements;
  const [dim, setDim] = useState<Dim>("business_unit");
  const [metric, setMetric] = useState<"headcount" | "fte">("headcount");
  const def = DIMS.find((x) => x.value === dim)!;
  const rows = d.workforce.breakdowns[dim].slice().sort((a, b) => Number(b[metric]) - Number(a[metric]));
  const selected = def.filter ? filters[def.filter] || undefined : undefined;
  const pick = (key: string) => {
    if (!def.filter) return;
    const clear: Partial<FilterState> = def.filter === "business_unit" ? { division: "", department: "" } : def.filter === "division" ? { department: "" } : {};
    onFilter({ [def.filter]: filters[def.filter] === key ? "" : key, ...clear } as Partial<FilterState>);
  };
  return (
    <Section title="Workforce">
      <div className="mt-2 grid gap-3 grid-cols-2 lg:grid-cols-4">
        <Tile label="Headcount" value={num(d.workforce.headcount)} note={`as at ${d.as_at}`} />
        <Tile label="FTE" value={num(d.workforce.fte, 1)} />
        <Tile label="Starters" value={num(m.starters)} note={`${d.period_from} to ${d.as_at}`} />
        <Tile label="Leavers" value={num(m.leavers)} note={m.on_notice === null ? "notice count shown for today onwards only" : `${num(m.on_notice)} currently on notice`} />
      </div>
      <ChartCard className="mt-3" title={`${metric === "fte" ? "FTE" : "Headcount"} by ${def.label.toLowerCase()}`}
        subtitle={def.filter ? "Click a bar to filter the whole dashboard to it; click again to clear." : "Grade is not a dashboard filter."}
        controls={<><Segmented label="Group by" value={dim} onChange={setDim} options={DIMS.map((x) => ({ value: x.value, label: x.label }))} />
          <Segmented label="Measure" value={metric} onChange={setMetric} options={[{ value: "headcount", label: "Headcount" }, { value: "fte", label: "FTE" }]} /></>}
        chart={<BarChart unit={metric === "fte" ? "FTE" : "people"} selected={selected} onSelect={def.filter ? pick : undefined}
          bars={rows.map((g) => ({ key: g.group, label: g.group, value: Number(g[metric]), display: metric === "fte" ? num(g.fte, 1) : num(g.headcount),
            detail: `${num(g.headcount)} people · ${num(g.fte, 1)} FTE` }))} />}
        table={
          <table className="w-full text-sm">
            <caption className="sr-only">Headcount and FTE by {def.label.toLowerCase()}</caption>
            <thead className="bg-surface-muted text-left text-ink-2"><tr>
              {[def.label, "Headcount", "FTE"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
            <tbody>
              {rows.length === 0 && <tr><td colSpan={3} className="px-3 py-6 text-center text-ink-2">No employees match these filters.</td></tr>}
              {rows.map((g) => (
                <tr key={g.group} className="border-t border-line"><th scope="row" className="px-3 py-2 text-left font-medium">{g.group}</th>
                  <td className="px-3 py-2">{num(g.headcount)}</td><td className="px-3 py-2">{num(g.fte, 1)}</td></tr>))}
            </tbody>
          </table>} />
    </Section>
  );
}

function Positions({ d }: { d: DashboardData }) {
  const p = d.positions;
  if (!p) return null;
  if (!p.available) return <Section title="Positions"><Unavailable text={p.reason} /></Section>;
  return (
    <Section title="Positions">
      <div className="mt-2 grid gap-3 grid-cols-2 lg:grid-cols-4">
        <Tile label="Approved positions" value={num(p.approved_positions)} note={`${num(p.approved_fte, 1)} FTE approved`} />
        <Tile label="Occupied FTE" value={num(p.occupied_fte, 1)} />
        <Tile label="Vacant FTE" value={num(p.vacant_fte, 1)} note={`${num(p.vacant_positions)} wholly vacant position(s)`} />
        <Tile label="Over-occupied" value={num(p.over_occupied)} tone={p.over_occupied ? "warn" : undefined} note="positions above approved FTE" />
      </div>
      <ChartCard className="mt-3" title="Approved FTE: filled vs vacant" subtitle="Share of the approved baseline that is occupied"
        chart={<SegmentBar unit="FTE" segments={[
          { label: "Occupied", value: Number(p.occupied_fte), display: num(p.occupied_fte, 1), color: "var(--viz-1)" },
          { label: "Vacant", value: Number(p.vacant_fte), display: num(p.vacant_fte, 1), color: "var(--viz-2)" }]} />}
        table={
          <table className="w-full text-sm"><caption className="sr-only">Approved FTE occupied and vacant</caption>
            <thead className="bg-surface-muted text-left text-ink-2"><tr><th scope="col" className="px-3 py-2 font-medium">Status</th><th scope="col" className="px-3 py-2 font-medium">FTE</th></tr></thead>
            <tbody><tr className="border-t border-line"><th scope="row" className="px-3 py-2 text-left font-medium">Occupied</th><td className="px-3 py-2">{num(p.occupied_fte, 1)}</td></tr>
              <tr className="border-t border-line"><th scope="row" className="px-3 py-2 text-left font-medium">Vacant</th><td className="px-3 py-2">{num(p.vacant_fte, 1)}</td></tr></tbody>
          </table>} />
    </Section>
  );
}

function Recruitment({ d }: { d: DashboardData }) {
  const r = d.recruitment;
  if (!r) return null;
  if ("available" in r) return <Section title="Recruitment"><Unavailable text={r.reason} /></Section>;
  return (
    <Section title="Recruitment">
      <div className="mt-2 grid gap-3 grid-cols-2 lg:grid-cols-4">
        <Tile label="Open vacancies" value={num(r.open_vacancies)} note={`${num(r.open_vacancy_fte, 1)} FTE`} />
        <Tile label="Pending starters" value={num(r.pending_starters)} note="offer accepted, not yet started" />
      </div>
    </Section>
  );
}

function FinanceTrend({ year, currency, businessUnit }: { year: string; currency: string; businessUnit: string }) {
  const [v, setV] = useState<Variance | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const ctl = new AbortController();
    setError(null);
    fetchVariance(year, "business_unit", currency, [], ctl.signal).then((r) => { if (!ctl.signal.aborted) setV(r); })
      .catch((e: unknown) => { if (!ctl.signal.aborted) { setV(null); setError(e instanceof Error ? e.message : "Could not load the monthly trend."); } });
    return () => ctl.abort();
  }, [year, currency]);
  if (error) return <p role="status" className="mt-3 text-sm text-warning">Monthly trend unavailable: {error}</p>;
  if (!v) return <p role="status" className="mt-3 text-sm text-ink-2">Loading monthly trend…</p>;
  const groups = v.groups.filter((g) => !businessUnit || g.group === businessUnit);
  const sum = (k: "budget" | "actual" | "forecast") => v.periods.map((_, i) => groups.reduce((a, g) => a + Number(g[k][i] ?? 0), 0));
  const budget = sum("budget"), actual = sum("actual"), forecast = sum("forecast");
  const lastActual = actual.reduce((l, x, i) => (x !== 0 ? i : l), -1);
  const lastForecast = forecast.reduce((l, x, i) => (x !== 0 ? i : l), -1);
  const firstForecast = forecast.findIndex((x) => x !== 0);
  const series = [
    { key: "budget", label: "Budget", color: "var(--color-ink-2)", dashed: true, values: budget.map((x) => x) },
    { key: "actual", label: "Actual", color: "var(--viz-1)", values: actual.map((x, i) => (i <= lastActual ? x : null)) },
    { key: "forecast", label: "Forecast", color: "var(--viz-2)", dashed: true, values: forecast.map((x, i) => (i >= firstForecast && i <= lastForecast ? x : null)) },
  ];
  const fmt = (n: number) => money(String(n), currency);
  const compact = (n: number) => new Intl.NumberFormat("en-GB", { notation: "compact", maximumFractionDigits: 1 }).format(n);
  return (
    <ChartCard className="mt-3" title={`Monthly budget, actual and forecast${businessUnit ? ` · ${businessUnit}` : ""}`}
      subtitle={`${year} in ${currency}. Hover for each month.${v.budget_ref ? "" : " No approved budget yet."}`}
      chart={<LineChart periods={v.periods} series={series} fmt={fmt} fmtAxis={compact} />}
      table={
        <table className="w-full text-sm">
          <caption className="sr-only">Monthly budget, actual and forecast</caption>
          <thead className="bg-surface-muted text-left text-ink-2"><tr>{["Month", "Budget", "Actual", "Forecast"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
          <tbody>{v.periods.map((p, i) => (
            <tr key={p} className="border-t border-line"><th scope="row" className="px-3 py-2 text-left font-medium">{p}</th>
              <td className="px-3 py-2">{fmt(budget[i])}</td><td className="px-3 py-2">{series[1].values[i] === null ? "—" : fmt(actual[i])}</td>
              <td className="px-3 py-2">{series[2].values[i] === null ? "—" : fmt(forecast[i])}</td></tr>))}</tbody>
        </table>} />
  );
}

function Finance({ d, bu }: { d: DashboardData; bu: string }) {
  const f = d.finance;
  if (!f) return null;
  if (!f.available) return <Section title="Budget, actual and forecast"><Unavailable text={f.reason} /></Section>;
  return (
    <Section title={`Budget, actual and forecast · ${f.year}`}>
      <FinanceHero f={f} />
      <p className="mt-2 text-xs text-ink-2">{f.budget_ref ?? "No approved budget yet"} · latest forecast {f.forecast_ref ?? "none"} (see Budgets &amp; Forecasts).</p>
      <CostBreakdown t={f.cost_table} currency={f.currency} />
      {bu && <p className="mt-2 text-xs text-ink-2">The figures above cover the whole company; the monthly chart below is for {bu}.</p>}
      <FinanceTrend year={f.year} currency={f.currency} businessUnit={bu} />
      {f.fx_notes.length > 0 && <p className="mt-2 text-xs text-ink-2">Converted at: {f.fx_notes.join("; ")}</p>}
    </Section>
  );
}

function Cost({ d }: { d: DashboardData }) {
  const c = d.cost;
  if (!c) return null;
  const ccys = Object.keys(c.fully_loaded_by_currency);
  return (
    <Section title="Employee cost">
      {c.fx_status !== "ok" && <p role="status" className="mt-2 text-sm text-warning bg-white border border-line rounded-lg p-3">
        Converted totals unavailable: {c.fx_status.replace(/\.?$/, ".")} Payroll-currency totals are shown below.</p>}
      <div className="mt-2 grid gap-3 grid-cols-2 lg:grid-cols-4">
        <Tile label={`Fully loaded cost (${d.reporting_currency})`} value={c.reporting ? money(c.reporting.fully_loaded, c.reporting.currency) : "—"} note="annual, FTE-adjusted" />
        <Tile label={`Base salary (${d.reporting_currency})`} value={c.reporting ? money(c.reporting.base_salary, c.reporting.currency) : "—"} />

      </div>
      <div className="mt-3 overflow-x-auto bg-white border border-line rounded-lg">
        <table className="w-full text-sm">
          <caption className="sr-only">Cost by payroll currency</caption>
          <thead className="bg-surface-muted text-left text-ink-2"><tr>
            {["Payroll currency", "Base salary", "Fully loaded"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
          <tbody>{ccys.map((k) => (
            <tr key={k} className="border-t border-line"><th scope="row" className="px-3 py-2 text-left font-medium">{k}</th>
              <td className="px-3 py-2">{c.base_salary_by_currency[k] === undefined ? "—" : money(c.base_salary_by_currency[k], k)}</td>
              <td className="px-3 py-2">{money(c.fully_loaded_by_currency[k] ?? "0", k)}</td></tr>))}</tbody>
        </table>
      </div>
      {(c.warnings > 0 || !c.complete) && <p className="mt-2 text-sm text-warning">
        {c.warnings} calculation warning(s); cost may be understated; {c.skipped_employees} employee(s) skipped.</p>}
    </Section>
  );
}

function External({ d }: { d: DashboardData }) {
  const x = d.external;
  if (!x) return null;
  if (!x.available) return <Section title="External workforce"><Unavailable text={x.reason} /></Section>;
  return (
    <Section title="External workforce">
      <div className="mt-2 grid gap-3 grid-cols-2 lg:grid-cols-4">
        <Tile label="Active engagements" value={num(x.active_engagements)} />
        <Tile label={`Ending or renewing in ${x.window_days} days`} value={num(x.expiring_soon)} tone={x.expiring_soon ? "warn" : undefined} />
        <Tile label="Overdue" value={num(x.overdue)} tone={x.overdue ? "warn" : undefined} note="past end/renewal date, still open" />
        {x.money && <>
          <Tile label="Commitment" value={money(x.money.commitment, x.money.currency)} />
          <Tile label="Spend to date" value={money(x.money.spend, x.money.currency)} /></>}
      </div>
      {x.money_unavailable && <p role="status" className="mt-2 text-sm text-warning">External amounts unavailable: {x.money_unavailable}</p>}
      {x.upcoming.length > 0 && (
        <ul className="mt-3 bg-white border border-line rounded-lg divide-y divide-line text-sm">
          {x.upcoming.map((a, i) => <li key={i} className="px-3 py-2"><span className="font-medium">{a.reference}</span> — {a.message} <span className="text-ink-2">({a.severity})</span></li>)}</ul>)}
      {x.upcoming.length > 0 && x.expiring_soon + x.overdue > x.upcoming.length && <p className="mt-1 text-xs text-ink-2">Showing {x.upcoming.length} of {x.expiring_soon + x.overdue}, overdue first.</p>}
    </Section>
  );
}

export function DashboardPage() {
  const { me } = useAuth();
  // A login limited to some business units or divisions sees only those, starting on its own (first) unit.
  const scoped = !!me && (me.scope_business_unit_ids.length > 0 || me.scope_division_ids.length > 0);
  const [units, setUnits] = useState<ScorecardUnit[] | null>(null);
  const [view, setView] = useState<"dashboard" | "scorecard">("dashboard");
  useEffect(() => { fetchUnits().then(setUnits).catch(() => setUnits([])); }, []);
  const home = scoped && units?.length ? choices(units)[0] : null;
  const [filters, setFiltersRaw] = useState<FilterState>(initial);
  const setFilters = (v: FilterState | ((f: FilterState) => FilterState)) => setFiltersRaw((f) => {
    const n = typeof v === "function" ? v(f) : v;
    return home && !n.business_unit ? { ...n, business_unit: home.business_unit, division: home.division } : n;
  });
  useEffect(() => { if (home) setFilters((f) => f); }, [home?.value]); // eslint-disable-line react-hooks/exhaustive-deps
  const [data, setData] = useState<DashboardData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (scoped && (units === null || (home && !filters.business_unit))) return; // wait for the login's own unit
    const ctl = new AbortController();
    setError(null);
    setLoading(true);
    fetchDashboard({ ...filters }, ctl.signal)
      .then((r) => { if (!ctl.signal.aborted) { setData(r); setLoading(false); } })
      .catch((e: unknown) => {
        if (ctl.signal.aborted) return;
        setData(null); setLoading(false);
        setError(e instanceof ApiError ? e.message : "Could not load the dashboard.");
      });
    return () => ctl.abort();
  }, [filters, scoped, units]); // eslint-disable-line react-hooks/exhaustive-deps

  const onFilter = (patch: Partial<FilterState>) => setFilters((f) => ({ ...f, ...patch }));
  const chips = (Object.entries({ business_unit: "Business unit", division: "Division", department: "Department", legal_entity: "Entity",
    country: "Country", cost_centre: "Cost centre", slt: "SLT", exco: "ExCo" }) as [keyof FilterState, string][]).filter(([k]) => filters[k]);
  return (
    <section>
      <h1 className="text-2xl font-semibold">Executive Dashboard</h1>
      <p className="mt-1 text-sm text-ink-2">Live from the system of record. Costs are annual and FTE-adjusted; converted only for reporting, using the Finance FX policy.</p>
      {units && units.length > 0 && <div role="tablist" aria-label="Dashboard view" className="mt-3 flex gap-2 border-b border-line">
        {(["dashboard", "scorecard"] as const).map((v) => (
          <button key={v} type="button" role="tab" aria-selected={view === v} onClick={() => setView(v)}
            className={`px-4 py-2 text-sm border-b-2 ${view === v ? "border-brand font-medium" : "border-transparent text-ink-2"}`}>{v === "dashboard" ? "Dashboard" : "Scorecard"}</button>))}</div>}
      {view === "scorecard" && units && units.length > 0 && <ScorecardPage start={filters.business_unit ? { business_unit: filters.business_unit, division: filters.division } : undefined} />}
      {view === "dashboard" && <>
      <DashboardFilters value={filters} onChange={setFilters} units={scoped ? units ?? [] : undefined} />
      {chips.length > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-2 text-sm" aria-label="Active filters">
          <span className="text-ink-2">Filtered to:</span>
          {chips.map(([k, label]) => (
            <span key={k} className="inline-flex items-center gap-1 rounded-full bg-brand-subtle px-3 py-1 text-brand">
              {label}: <strong>{filters[k]}</strong>
              <button type="button" aria-label={`Remove ${label} filter`} className="ml-1 hover:text-brand-hover"
                onClick={() => onFilter({ [k]: "", ...(k === "business_unit" ? { division: "", department: "" } : k === "division" ? { department: "" } : {}) } as Partial<FilterState>)}>×</button>
            </span>))}
          <button type="button" className="underline text-ink-2" onClick={() => setFilters((f) => ({ ...initial(), as_at: f.as_at, period_from: f.period_from, currency: f.currency }))}>Clear all</button>
        </div>)}
      {error && <p role="alert" className="mt-4 text-danger">{error}</p>}
      {loading && <p role="status" className="mt-4 text-ink-2">{data ? "Updating…" : "Loading…"}</p>}
      {data && <div aria-busy={loading} className={loading ? "opacity-50" : ""}>
        <Workforce d={data} filters={filters} onFilter={onFilter} /><Positions d={data} /><Recruitment d={data} /><Finance d={data} bu={filters.business_unit} /><Cost d={data} /><External d={data} />
        {Object.keys(data.unavailable).length > 0 && (<Section title="Not available yet">
          <ul className="mt-2 bg-white border border-line rounded-lg divide-y divide-line text-sm">
            {Object.entries(data.unavailable).map(([k, v]) => <li key={k} className="px-3 py-2"><span className="font-medium">{k.replace(/_/g, " ")}</span> — {v}</li>)}</ul>
        </Section>)}
      </div>}</>}
    </section>
  );
}
