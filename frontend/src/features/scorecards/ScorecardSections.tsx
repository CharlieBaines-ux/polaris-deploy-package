import { BarChart } from "../dashboard/charts/BarChart";
import { ChartCard, Segmented } from "../dashboard/charts/ChartCard";
import { money, num, Section, Tile, TileGrid, Unavailable } from "../../components/metrics";
import { CostBreakdown, FinanceHero, Meter, Pill } from "../dashboard/FinanceVisual";
import type { Scorecard } from "./api";
import { useState } from "react";

const label = (s: string) => s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
const signed = (v: string, dp = 1) => `${Number(v) > 0 ? "+" : ""}${num(v, dp)}`;
const th = "px-3 py-2 font-medium";
const td = "px-3 py-2";

export function WorkforceBlock({ s }: { s: Scorecard }) {
  const w = s.workforce;
  const [dim, setDim] = useState<"by_division" | "by_department">("by_division");
  const rows = w[dim].slice().sort((a, b) => Number(b.fte) - Number(a.fte));
  const over = w.fte_vs_approved !== null && Number(w.fte_vs_approved) > 0;
  return (
    <Section title="Headcount and FTE against approved">
      <TileGrid>
        <Tile label="Headcount" value={num(w.headcount)} note={`as at ${s.as_at}`} />
        <Tile label="FTE" value={num(w.fte, 1)} />
        <Tile label="Approved FTE" value={w.approved_fte === null ? "—" : num(w.approved_fte, 1)} note={w.positions ? `${num(w.positions.approved_positions)} approved positions` : "needs position access"} />
        <Tile label="FTE vs approved" value={w.fte_vs_approved === null ? "—" : signed(w.fte_vs_approved)} tone={over ? "warn" : undefined}
          note={over ? "employed FTE is above the approved baseline" : "employed minus approved FTE"} />
      </TileGrid>
      {w.approved_fte !== null && Number(w.approved_fte) > 0 && (
        <div className="mt-3 bg-white border border-line rounded-lg p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="font-medium">Employed FTE against approved</p>
            <Pill variance={Number(w.fte) - Number(w.approved_fte)} pct={String(((Number(w.fte) - Number(w.approved_fte)) / Number(w.approved_fte)) * 100)} />
          </div>
          <div className="mt-3"><Meter value={Number(w.fte)} budget={Number(w.approved_fte)} height="h-4" /></div>
          <p className="mt-2 text-xs text-ink-2">{num(w.fte, 1)} FTE employed; the black tick is the approved baseline of {num(w.approved_fte, 1)} FTE. Over means more people than approved; under means open capacity.</p>
        </div>)}
      <ChartCard className="mt-3" title={`FTE by ${dim === "by_division" ? "division" : "department"}`}
        controls={<Segmented label="Group by" value={dim} onChange={setDim} options={[{ value: "by_division", label: "Division" }, { value: "by_department", label: "Department" }]} />}
        chart={<BarChart unit="FTE" bars={rows.map((g) => ({ key: g.group, label: g.group, value: Number(g.fte), display: num(g.fte, 1), detail: `${num(g.headcount)} people · ${num(g.fte, 1)} FTE` }))} />}
        table={<table className="w-full text-sm"><caption className="sr-only">Headcount and FTE by group</caption>
          <thead className="bg-surface-muted text-left text-ink-2"><tr>{["Group", "Headcount", "FTE"].map((h) => <th key={h} scope="col" className={th}>{h}</th>)}</tr></thead>
          <tbody>{rows.map((g) => <tr key={g.group} className="border-t border-line"><th scope="row" className={`${td} text-left font-medium`}>{g.group}</th>
            <td className={td}>{num(g.headcount)}</td><td className={td}>{num(g.fte, 1)}</td></tr>)}</tbody></table>} />
    </Section>
  );
}

export function PeopleBlock({ s }: { s: Scorecard }) {
  const m = s.movements, r = s.recruitment;
  return (
    <Section title="Starters, leavers and recruitment">
      <TileGrid>
        <Tile label="Starters" value={num(m.starters)} note={`${s.period_from} to ${s.as_at}`} />
        <Tile label="Leavers" value={num(m.leavers)} note={`${s.period_from} to ${s.as_at}`} />
        <Tile label="Expected leavers" value={num(m.expected_leavers_total)} note="leave date on or after the as-at date" />
        {r && <Tile label="Open vacancies" value={num(r.open_vacancies)} note={`${num(r.open_vacancy_fte, 1)} FTE · ${num(r.pending_starters)} pending starter(s)`} />}
      </TileGrid>
      <div className="mt-3 grid gap-3 md:grid-cols-2">
        <PeopleList title="Expected leavers" total={m.expected_leavers_total} empty="No expected leavers."
          rows={m.expected_leavers.map((x) => [x.employee_id, x.expected_leave_date])} head={["Employee", "Expected leave date"]} />
        {r && <PeopleList title="Pending starters" total={r.pending_starters_total} empty="No pending starters."
          rows={r.pending_starter_list.map((x) => [`${x.starter_ref} · ${x.position_id}`, x.expected_start_date])} head={["Starter · position", "Expected start"]} />}
      </div>
    </Section>
  );
}

function PeopleList({ title, rows, total, empty, head }: { title: string; rows: string[][]; total: number; empty: string; head: string[] }) {
  return (
    <div className="bg-white border border-line rounded-lg overflow-x-auto">
      <table className="w-full text-sm"><caption className="text-left px-3 pt-3 font-medium">{title}</caption>
        <thead className="text-left text-ink-2"><tr>{head.map((h) => <th key={h} scope="col" className={th}>{h}</th>)}</tr></thead>
        <tbody>{rows.length === 0 ? <tr><td colSpan={2} className={`${td} text-ink-2`}>{empty}</td></tr>
          : rows.map(([a, b]) => <tr key={a} className="border-t border-line"><td className={td}>{a}</td><td className={td}>{b}</td></tr>)}</tbody>
      </table>
      {total > rows.length && <p className="px-3 pb-2 text-xs text-ink-2">Showing {rows.length} of {total}.</p>}
    </div>
  );
}

export function CostBlock({ s }: { s: Scorecard }) {
  const c = s.cost, b = s.budget;
  if (!c) return null;
  const empBudget = b?.available ? b.key_variances.find((k) => k.category === "employee_cost") : undefined;
  return (
    <Section title="Employee cost against budget">
      {c.fx_status !== "ok" && <p role="status" className="mt-2 text-sm text-warning">Converted totals unavailable: {c.fx_status}</p>}
      <TileGrid>
        <Tile label={`Fully loaded run rate (${s.reporting_currency})`} value={c.reporting ? money(c.reporting.fully_loaded, c.reporting.currency) : "—"} note="annual, FTE-adjusted, today's register" />
        <Tile label={`Base salary (${s.reporting_currency})`} value={c.reporting ? money(c.reporting.base_salary, c.reporting.currency) : "—"} />
        {empBudget && b?.available && <>
          <Tile label="Employee cost budget YTD" value={money(empBudget.ytd_budget, b.currency)} />
          <Tile label="Employee cost actual YTD" value={money(empBudget.ytd_actual, b.currency)}
            note={`${money(empBudget.variance, b.currency)} vs budget${empBudget.variance_pct === null ? "" : ` (${signed(empBudget.variance_pct, 2)}%)`}`} /></>}
      </TileGrid>
      {c.warnings > 0 && <p className="mt-2 text-sm text-warning">{c.warnings} calculation warning(s); cost may be understated.</p>}
      {!c.complete && <p className="mt-2 text-sm text-warning">{c.skipped_employees} employee(s) could not be costed and are left out.</p>}
    </Section>
  );
}

export function BudgetBlock({ s }: { s: Scorecard }) {
  const b = s.budget;
  if (!b) return null;
  if (!b.available) return <Section title="Budget, actual and forecast"><Unavailable text={b.reason} /></Section>;
  const kv = b.key_variances.slice(0, 8);
  const max = Math.max(1, ...kv.map((k) => Math.abs(Number(k.variance))));
  return (
    <Section title={`Budget, actual and forecast · ${b.year}`}>
      <FinanceHero f={b} />
      <p className="mt-2 text-xs text-ink-2">{b.budget_ref ?? "No approved budget yet"} · {b.forecast_ref ? `${b.forecast_ref}, full-year budget ${money(b.full_year_budget, b.currency)}` : "no forecast run yet"}.</p>
      <CostBreakdown t={b.cost_table} currency={b.currency} />
      <div className="mt-3 bg-white border border-line rounded-lg p-4">
        <h3 className="font-semibold">Biggest variances, year to date</h3>
        <p className="text-xs text-ink-2">Actual minus budget by cost line. Bars to the right are over budget, to the left under.</p>
        {kv.length === 0 ? <p className={`${td} text-ink-2`}>No budget or actuals for this unit yet.</p> : (
          <ul className="mt-3 space-y-2">{kv.map((k) => {
            const v = Number(k.variance), w = `${(Math.abs(v) / max) * 50}%`;
            return (
              <li key={k.category} className="grid grid-cols-[9rem_1fr_9rem] items-center gap-3 text-sm">
                <span className="truncate">{label(k.category)}</span>
                <div className="relative h-3 rounded bg-surface-muted" role="img" aria-label={`${label(k.category)} variance ${money(k.variance, b.currency)}`}>
                  <div className="absolute inset-y-0 left-1/2 w-px bg-ink-2" aria-hidden />
                  <div className="absolute inset-y-0 rounded" style={{ width: w, [v > 0 ? "left" : "right"]: "50%", background: v > 0 ? "var(--color-warning)" : "var(--color-success)" }} />
                </div>
                <span className="text-right tabular-nums">{money(k.variance, b.currency)}{k.variance_pct === null ? "" : ` (${signed(k.variance_pct, 1)}%)`}</span>
              </li>);
          })}</ul>)}
        <details className="mt-3 text-sm"><summary className="cursor-pointer text-brand">Show the numbers</summary>
          <table className="mt-2 w-full text-sm"><caption className="sr-only">Key variances, year to date</caption>
            <thead className="text-left text-ink-2"><tr>{["Category", "Budget", "Actual", "Variance", "%"].map((h) => <th key={h} scope="col" className={th}>{h}</th>)}</tr></thead>
            <tbody>{b.key_variances.map((k) => <tr key={k.category} className="border-t border-line"><th scope="row" className={`${td} text-left font-medium`}>{label(k.category)}</th>
              <td className={td}>{money(k.ytd_budget, b.currency)}</td><td className={td}>{money(k.ytd_actual, b.currency)}</td>
              <td className={td}>{money(k.variance, b.currency)}</td><td className={td}>{k.variance_pct === null ? "—" : `${signed(k.variance_pct, 2)}%`}</td></tr>)}</tbody>
          </table></details>
      </div>
      {b.fx_notes.length > 0 && <p className="mt-2 text-xs text-ink-2">Converted at: {b.fx_notes.join("; ")}</p>}
    </Section>
  );
}

export function ExternalBlock({ s }: { s: Scorecard }) {
  const x = s.external;
  if (!x) return null;
  return (
    <Section title="External workforce">
      <TileGrid>
        <Tile label="Active engagements" value={num(x.active_engagements)} note="allocated to this unit" />
        <Tile label={`Ending or renewing in ${x.window_days} days`} value={num(x.expiring_soon)} tone={x.expiring_soon ? "warn" : undefined}
          note={x.expiring_soon ? "needs a renewal or end decision" : undefined} />
        <Tile label="Overdue" value={num(x.overdue)} tone={x.overdue ? "warn" : undefined} note="past end/renewal date, still open" />
        {x.money && <>
          <Tile label="Commitment (this unit's share)" value={money(x.money.commitment, x.money.currency)} />
          <Tile label="Spend to date (this unit's share)" value={money(x.money.spend, x.money.currency)} /></>}
      </TileGrid>
      {x.money_unavailable && <p role="status" className="mt-2 text-sm text-warning">External amounts unavailable: {x.money_unavailable}</p>}
    </Section>
  );
}
