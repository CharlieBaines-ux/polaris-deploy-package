import { api, type DashboardData } from "../../api/client";
import type { CostTable, Projection, YearEndForecast } from "../../components/Projection";

export interface Unit { code: string; name: string }
/** A business unit the caller may open (``whole_unit``) and/or the divisions of it they may open. */
export interface ScorecardUnit extends Unit { whole_unit: boolean; divisions: Unit[] }
export interface ScorecardChoice { value: string; label: string; business_unit: string; division: string }

/** One option per scorecard the caller may open: the whole unit, and each division inside it. */
export function choices(units: ScorecardUnit[]): ScorecardChoice[] {
  return units.flatMap((u) => [
    ...(u.whole_unit ? [{ value: u.code, label: `${u.code} · ${u.name} (whole unit)`, business_unit: u.code, division: "" }] : []),
    ...u.divisions.map((d) => ({ value: `${u.code}|${d.code}`, label: `${u.code} · ${d.code} · ${d.name}`, business_unit: u.code, division: d.code })),
  ]);
}
type Breakdown = { group: string; headcount: number; fte: string }[];
type Positions = Extract<NonNullable<DashboardData["positions"]>, { available: true }>;

export interface KeyVariance { category: string; ytd_budget: string; ytd_actual: string; variance: string; variance_pct: string | null }
export type BudgetBlock = { available: false; reason: string } | {
  available: true; year: string; budget_ref: string | null; currency: string; periods_to_date: string[];
  ytd_budget: string; ytd_actual: string; ytd_variance: string; ytd_variance_pct: string | null; full_year_budget: string; projection?: Projection; cost_table?: CostTable; year_end_forecast?: YearEndForecast;
  key_variances: KeyVariance[]; forecast_ref: string | null; forecast_remaining: string | null; fx_notes: string[];
};

export interface Scorecard {
  business_unit: Unit; division: Unit | null; as_at: string; period_from: string; reporting_currency: string;
  workforce: { headcount: number; fte: string; by_division: Breakdown; by_department: Breakdown;
    approved_fte: string | null; fte_vs_approved: string | null; positions?: Positions };
  movements: { starters: number; leavers: number; on_notice: number | null;
    expected_leavers: { employee_id: string; expected_leave_date: string }[]; expected_leavers_total: number };
  recruitment?: { open_vacancies: number; open_vacancy_fte: string; pending_starters: number;
    pending_starter_list: { starter_ref: string; position_id: string; expected_start_date: string }[]; pending_starters_total: number };
  cost?: NonNullable<DashboardData["cost"]>;
  budget?: BudgetBlock;
  external?: { active_engagements: number; window_days: number; expiring_soon: number; overdue: number;
    money: { currency: string; commitment: string; spend: string } | null; money_unavailable?: string };
}

export const fetchUnits = () => api<{ units: ScorecardUnit[] }>("/scorecards/slt/units").then((r) => r.units);
export const fetchScorecard = (q: { business_unit: string; division: string; as_at: string; period_from: string; currency: string }, signal?: AbortSignal) =>
  api<Scorecard>(`/scorecards/slt?${new URLSearchParams(Object.entries(q).filter(([, v]) => v !== ""))}`, { signal });
