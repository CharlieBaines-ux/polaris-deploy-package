import type { CostTable, Projection, YearEndForecast } from "../components/Projection";
const TOKEN_KEY = "swp.token";
export const SESSION_ENDED_EVENT = "swp:session-ended";

export function getToken(): string | null {
  try { return sessionStorage.getItem(TOKEN_KEY); } catch { return null; }
}
export function setToken(token: string | null): void {
  try { if (token) sessionStorage.setItem(TOKEN_KEY, token); else sessionStorage.removeItem(TOKEN_KEY); } catch { /* storage blocked */ }
}

/** A 401 on a request that carried a token means the session expired or was revoked: drop the token so it is not
 * reused, and let the app return to login. A 401 without a token (failed login) is not a session end. */
export function endSessionIfExpired(status: number, token: string | null): void {
  if (status === 401 && token) {
    setToken(null);
    window.dispatchEvent(new Event(SESSION_ENDED_EVENT));
  }
}

/** A readable message from an API error body. A validation error lists each problem's `msg` and field only: the raw
 * body also echoes the submitted value (such as a password), which must never reach the screen. */
export function detailMessage(detail: unknown, fallback: string): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const lines = detail.map((d) => {
      const x = d as { msg?: unknown; loc?: unknown };
      const field = Array.isArray(x.loc) ? String(x.loc[x.loc.length - 1] ?? "") : "";
      return typeof x.msg === "string" ? (field ? `${field}: ${x.msg}` : x.msg) : "";
    }).filter(Boolean);
    if (lines.length) return lines.join("; ");
  }
  return fallback;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken();
  const res = await fetch(`/api/v1${path}`, {
    ...init,
    headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...init.headers },
  });
  if (!res.ok) {
    endSessionIfExpired(res.status, token);
    let detail = res.statusText;
    try { detail = detailMessage((await res.json()).detail, detail); } catch { /* non-JSON */ }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

export async function login(email: string, password: string): Promise<void> {
  const body = new URLSearchParams({ username: email, password });
  const { access_token } = await api<{ access_token: string }>("/auth/login", { method: "POST", body });
  setToken(access_token);
}

export interface PageLink { path: string; label: string }
/** `pages` is the server's list of the tabs this login may see, in order; the UI shows exactly these. */
export interface Me {
  email: string; role: string; role_label: string; permissions: string[]; pages: PageLink[];
  scope_business_unit_ids: string[]; scope_division_ids: string[];
}
export const fetchMe = () => api<Me>("/auth/me");

export interface EmployeeRow {
  employee_id: string; job_title: string; grade: string; business_unit: string; division: string;
  department: string; legal_entity: string; country: string; work_location: string;
  cost_centre: string; fte: string | null; lifecycle_status: string; contract_type: string;
  manager_id: string | null; slt_member_id?: string | null; exco_id?: string | null; start_date: string; salary?: { base_salary: string; currency_code: string } | null;
}
export interface EmployeePage { total: number; items: EmployeeRow[]; limit: number; offset: number }
export const fetchEmployees = (p: { asAt: string; q: string; offset: number; limit: number; teamOf?: string }) =>
  api<EmployeePage>(`/employees?${new URLSearchParams({ as_at: p.asAt, q: p.q, offset: String(p.offset), limit: String(p.limit), ...(p.teamOf ? { team_of: p.teamOf } : {}) })}`);

export interface PositionRow {
  position_id: string; status: string; effective_status: string; job_title: string; grade: string;
  business_unit: string; division: string; department: string; approved_fte: string;
  occupied_fte: string; vacant_fte: string; over_occupied: boolean; occupants: string[];
}
export const fetchPositions = (asAt: string, status: string) =>
  api<PositionRow[]>(`/positions?${new URLSearchParams({ as_at: asAt, ...(status ? { status } : {}) })}`);

export interface Reconciliation {
  approved_positions: number; approved_fte: string; occupied_fte: string; vacant_fte: string;
  vacant_positions: string[]; over_occupied: string[]; mismatches: { employee_id: string; issue: string }[];
}
export const fetchReconciliation = (asAt: string) => api<Reconciliation>(`/positions/reconciliation?as_at=${asAt}`);

export interface ImportJob {
  job_id: string; import_type: string; filename: string; status: string; row_count: number;
  error_count: number; errors: { row: number; field: string | null; message: string }[];
  warnings?: { row: number; field: string | null; message: string }[];
}
export function previewImport(type: string, file: File): Promise<ImportJob> {
  const body = new FormData();
  body.append("file", file);
  return api<ImportJob>(`/imports/${type}/preview`, { method: "POST", body });
}
export const commitImport = (id: string) => api<ImportJob>(`/imports/jobs/${id}/commit`, { method: "POST" });

export interface CostGroup {
  group: string; headcount: number; fte: string; total_actual_cost: string; total_fte_cost: string;
  original_by_currency: Record<string, string>;
}
export interface CostSummary {
  reporting_currency: string; groups: CostGroup[]; grand_total_actual_cost: string;
  skipped: { employee_id: string; reason: string }[]; warnings: string[];
}
export const fetchCostCurrencies = () => api<{ default: string; allowed: string[] }>("/costs/reporting-currencies");
export const fetchCostSummary = (asAt: string, groupBy: string, currency: string) =>
  api<CostSummary>(`/costs/summary?${new URLSearchParams({ as_at: asAt, group_by: groupBy, currency })}`);

export interface Engagement {
  engagement_id: string; engagement_type: string; status: string; end_date: string | null;
  contractor: { name: string } | null; provider: { name: string } | null; allocation_total: string;
  utilisation: string | null; commencement_blockers: string[]; total_contract_value?: string; currency_code?: string;
}
export interface ExternalAlert { type: string; severity: "high" | "medium" | "low"; reference: string; message: string }
export const fetchEngagements = (asAt: string) => api<Engagement[]>(`/external/engagements?as_at=${asAt}`);
export const fetchExternalAlerts = (asAt: string) => api<ExternalAlert[]>(`/external/alerts?as_at=${asAt}`);

export interface ApprovalSummary {
  id: string; request_type: string; business_unit?: string | null; subject_id: string; title: string; status: string; requester: string | null;
  round: number; current_step: { name: string; role: string; due_at: string | null } | null;
}
export interface ApprovalDetail extends ApprovalSummary {
  steps: { round: number; name: string; role: string; status: string; note: string | null }[];
  decisions: { round: number; decision: string; actor: string | null; on_behalf_of: string | null; comment: string | null; comment_hidden?: boolean; at: string }[];
  context?: Record<string, unknown>;
}
export const fetchInbox = () => api<ApprovalSummary[]>("/approvals/inbox");
export const fetchApprovalRequests = () => api<ApprovalSummary[]>("/approvals/requests");
export const fetchApproval = (id: string) => api<ApprovalDetail>(`/approvals/requests/${id}`);
export const decideApproval = (id: string, decision: "approve" | "reject" | "return", comment: string) =>
  api<ApprovalDetail>(`/approvals/requests/${id}/decide`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ decision, comment }),
  });

export interface OfferRow {
  offer_ref: string; status: string; position_id: string; business_unit?: string; candidate_name: string; job_title: string; grade: string;
  current_version: number; approved_version: number | null;
  terms: { proposed_salary: string; final_salary: string | null; currency_code: string; computed: { annual_fully_loaded_cost: string; variance_vs_approved: string | null; salary_above_range: boolean; salary_above_vacancy_range?: boolean; over_total_cost: boolean; non_standard_pay: boolean } };
}
export const fetchOffers = () => api<OfferRow[]>("/offers");

export interface Overview {
  as_at: string; headcount: number; fte: string; total_employee_records: number;
  lifecycle_status_all_time: Record<string, number>;
  by_business_unit: { code: string; headcount: number }[]; by_country: { code: string; headcount: number }[];
  by_legal_entity: { code: string; headcount: number }[];
  positions: { approved: number; approved_fte: string; occupied_fte: string; vacant_fte: string; vacant_positions: number; over_occupied: number };
  data_quality: { employees_without_compensation: number; position_employee_mismatches: number };
  pending_approvals: number; users: number; audit_events: number; audit_chain_intact: boolean;
}
export const fetchOverview = (asAt: string) => api<Overview>(`/admin/overview?as_at=${asAt}`);

export interface RefItem { code: string; name: string; is_active: boolean; parent_code?: string }
export const fetchRef = (slug: string) => api<RefItem[]>(`/organisation/${slug}`);

export interface DashboardQuery {
  business_unit: string; division: string; department: string; legal_entity: string;
  country: string; cost_centre: string; slt: string; exco: string;
}
export interface DashboardData {
  as_at: string; period_from: string; reporting_currency: string; filters: Partial<DashboardQuery>;
  workforce: {
    headcount: number; fte: string; by_business_unit: { group: string; headcount: number; fte: string }[];
    breakdowns: Record<"business_unit" | "division" | "department" | "country" | "legal_entity" | "grade", { group: string; headcount: number; fte: string }[]>;
  };
  movements: { starters: number; leavers: number; on_notice: number | null };
  positions?: { available: false; reason: string } | {
    available: true; approved_positions: number; approved_fte: string; occupied_fte: string;
    vacant_fte: string; vacant_positions: number; over_occupied: number };
  finance?: { available: false; reason: string } | { available: true; year: string; budget_ref: string | null; ytd_budget: string; ytd_actual: string; ytd_variance: string; ytd_variance_pct: string | null; forecast_ref: string | null; projection?: Projection; cost_table?: CostTable; year_end_forecast?: YearEndForecast; currency: string; fx_notes: string[] };
  recruitment?: { open_vacancies: number; open_vacancy_fte: string; pending_starters: number } | { available: false; reason: string };
  unavailable: Record<string, string>;
  cost?: {
    base_salary_by_currency: Record<string, string>; fully_loaded_by_currency: Record<string, string>;
    reporting: { currency: string; base_salary: string; fully_loaded: string } | null; fx_status: string;
    skipped_employees: number; complete: boolean; warnings: number;
  };
  external?: { available: false; reason: string } | {
    available: true; active_engagements: number; expiring_soon: number; overdue: number; window_days: number; org_filter_applied: boolean;
    upcoming: ExternalAlert[];
    money: { currency: string; commitment: string; spend: string } | null; money_unavailable?: string };
}
export const fetchDashboard = (q: Record<string, string>, signal?: AbortSignal) =>
  api<DashboardData>(`/dashboard/executive?${new URLSearchParams(Object.entries(q).filter(([, v]) => v !== ""))}`, { signal });

export interface Vacancy {
  vacancy_ref: string; position_id: string; business_unit?: string | null; fte: string; status: string; opened_on: string;
  initiated_on: string | null; target_start_date: string | null; hiring_manager_id: string | null;
  slt_owner_id: string | null; agency: string | null; closed_reason: string | null; replacement_for?: string | null;
  proposed_salary_min?: string | null; proposed_salary_max?: string | null; currency_code?: string | null; outside_position_range?: boolean | null; candidates?: CandidateRow[];
}
export interface CandidateRow { candidate_ref: string; name: string; source: string | null; stage: string; offer_ref: string | null }
export interface StarterRow {
  starter_ref: string; status: string; employee_id: string | null; position_id: string; business_unit?: string | null; offer_ref: string;
  candidate_name: string; expected_start_date: string; accepted_on: string; actual_start_date: string | null;
}
const post = <T,>(path: string, body?: unknown) => api<T>(path, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
export const fetchVacancies = () => api<Vacancy[]>("/recruitment/vacancies");
const e = encodeURIComponent;
export const fetchVacancy = (ref: string, signal?: AbortSignal) => api<Vacancy>(`/recruitment/vacancies/${e(ref)}`, { signal });
export const openVacancy = (b: { position_id: string; fte: string; target_start_date?: string; proposed_salary_min?: string; proposed_salary_max?: string }) => post<Vacancy>("/recruitment/vacancies", b);
export const setVacancySalaryRange = (ref: string, min: string | null, max: string | null) =>
  api<Vacancy>(`/recruitment/vacancies/${e(ref)}/salary-range`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ proposed_salary_min: min, proposed_salary_max: max }) });
export const initiateVacancy = (ref: string) => post<Vacancy>(`/recruitment/vacancies/${e(ref)}/initiate`);
export const cancelVacancy = (ref: string, reason: string) => post<Vacancy>(`/recruitment/vacancies/${e(ref)}/cancel`, { reason });
export const addCandidate = (ref: string, name: string) => post<CandidateRow>(`/recruitment/vacancies/${e(ref)}/candidates`, { name });
export const setStage = (ref: string, stage: string, reason?: string) => post<CandidateRow>(`/recruitment/candidates/${e(ref)}/stage`, { stage, reason });
export interface RaiseOfferBody { proposed_salary: string; final_salary?: string; currency_code: string; contract_type: string; start_date: string; bonus_target: string; benefits_cost: string }
export const raiseOffer = (ref: string, b: RaiseOfferBody) => post<{ offer_ref: string }>(`/recruitment/candidates/${e(ref)}/offer`, b);
export const raiseVacancyOffer = (vacancy: string, candidate_name: string, b: RaiseOfferBody) => post<{ offer_ref: string }>(`/recruitment/vacancies/${e(vacancy)}/offer`, { ...b, candidate_name });
export const acceptOffer = (ref: string, acceptance_ref: string) => post<StarterRow>(`/offers/${e(ref)}/accept`, { acceptance_ref });
export const declineOffer = (ref: string, reason: string) => post<unknown>(`/offers/${e(ref)}/decline`, { reason });
export interface PipelineRow {
  position_id: string; job_title: string; grade: string; business_unit: string; division: string; department: string;
  approved_fte: string; occupied_fte: string; vacant_fte: string; stage: string; stage_label: string; next_action: string;
  vacancy_ref: string | null; candidates: number; offer_ref: string | null; candidate_name: string | null; starter_ref: string | null;
}
export const fetchPipeline = () => api<PipelineRow[]>("/recruitment/pipeline");
export const fetchStarters = () => api<StarterRow[]>("/starters");
export const assignEmployeeId = (ref: string, employee_id: string) => post<StarterRow>(`/starters/${e(ref)}/employee-id`, { employee_id });
export const commenceStarter = (ref: string, b: { actual_start_date: string; fte: string; working_pattern: string }) => post<StarterRow>(`/starters/${e(ref)}/commence`, b);
export const cancelStarter = (ref: string, reason: string) => post<StarterRow>(`/starters/${e(ref)}/cancel`, { reason });

export interface MovementRow {
  movement_ref: string; employee_id: string; kind: "assignment" | "capacity" | "compensation"; effective_from: string; reason: string;
  status: "draft" | "pending_approval" | "applied" | "rejected" | "cancelled"; change: Record<string, string> | null; applied_at: string | null;
}
export const fetchMovements = () => api<MovementRow[]>("/movements");
export const createMovement = (b: { employee_id: string; kind: MovementRow["kind"]; effective_from: string; reason: string; change: Record<string, string> }) =>
  post<MovementRow>("/movements", b);
export const submitMovement = (ref: string) => post<{ approval_request_id: string }>(`/movements/${e(ref)}/submit`);
export const cancelMovement = (ref: string) => post<MovementRow>(`/movements/${e(ref)}/cancel`);
export const recordNotice = (employee: string, expected_leave_date: string) =>
  post<unknown>(`/employees/${e(employee)}/lifecycle/notice`, { expected_leave_date });
export const recordLeaver = (employee: string, b: { actual_last_working_date: string; position_outcome: string; outcome_reason?: string; replacement_request: boolean }) =>
  post<{ replacement_vacancy_ref: string | null }>(`/employees/${e(employee)}/lifecycle/leave`, b);

export interface FinYear { label: string; start_date: string; end_date: string; periods: string[] }
export interface BudgetRow { budget_ref: string; year: string; version: number; status: string; lines: number; approved_at: string | null }
export interface VarianceGroup { group: string; budget: string[]; actual: string[]; forecast: string[]; variance: string[]; variance_pct: (string | null)[] }
export interface Variance {
  year: string; periods: string[]; group_by: string; currency: string; budget_ref: string | null; forecast_ref: string | null;
  rate_date: string; fx_notes: string[]; groups: VarianceGroup[]; filters: Record<string, string[]>; forecast_available: boolean;
  totals: { budget: string; actual: string; forecast: string; variance: string; variance_pct: string | null };
  projection: Projection | null; cost_table: CostTable | null; year_end_forecast: YearEndForecast | null;
}
export interface ForecastRow { forecast_ref: string; start_period: string; horizon_months: number; currency: string; assumptions: Record<string, string>; created_at: string }
export interface ForecastDetail extends ForecastRow {
  periods: string[]; headcount: number[]; planned_headcount: number[]; totals: Record<string, string[]>;
  components: Record<string, string[]>; by_business_unit: Record<string, string[]>; warnings: string[]; fx_notes: string[];
}
export const fetchYears = () => api<FinYear[]>("/finance/years");
export const createYear = (label: string, start_date: string) => post<FinYear>("/finance/years", { label, start_date });
export const fetchBudgets = (year?: string) => api<BudgetRow[]>(`/finance/budgets${year ? `?year=${e(year)}` : ""}`);
export const createBudget = (year_label: string) => post<BudgetRow>("/finance/budgets", { year_label });
export const submitBudget = (ref: string) => post<{ approval_request_id: string }>(`/finance/budgets/${e(ref)}/submit`);
export const cancelBudget = (ref: string) => post<BudgetRow>(`/finance/budgets/${e(ref)}/cancel`);
export const fetchVariance = (year: string, group_by: string, currency: string, filters: [string, string][] = [], signal?: AbortSignal) =>
  api<Variance>(`/finance/variance?${new URLSearchParams([["year", year], ["group_by", group_by], ["currency", currency], ...filters])}`, { signal });
export const fetchForecasts = () => api<ForecastRow[]>("/finance/forecasts");
export const fetchForecast = (ref: string, signal?: AbortSignal) => api<ForecastDetail>(`/finance/forecasts/${e(ref)}`, { signal });
export const createForecast = (b: { start: string; horizon_months: number; currency: string; assumptions: Record<string, string> }) =>
  post<ForecastDetail>("/finance/forecasts", b);

export interface PayrollIssue {
  severity: "error" | "warning" | "info"; code: string; employee_id: string; field: string | null; currency: string | null;
  hr_value: string | null; finance_value: string | null; variance: string | null; message: string;
}
export interface PayrollReconciliation {
  period: string; tolerance_pct: string; fx_gaps: string[]; issues: PayrollIssue[];
  summary: {
    matched: number; hr_only: number; finance_only: number; finance_records: number; errors: number; warnings: number;
    info: number; hr_total: Record<string, string>; finance_total: Record<string, string>;
  };
}
const reconQuery = (period: string, tolerance: string) => new URLSearchParams({ period, tolerance_pct: tolerance || "0" });
export const fetchPayrollReconciliation = (period: string, tolerance: string, signal?: AbortSignal) =>
  api<PayrollReconciliation>(`/reconciliation?${reconQuery(period, tolerance)}`, { signal });
export async function downloadReconciliationCsv(period: string, tolerance: string): Promise<void> {
  const token = getToken();
  const res = await fetch(`/api/v1/reconciliation/issues.csv?${reconQuery(period, tolerance)}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!res.ok) {
    endSessionIfExpired(res.status, token);
    throw new ApiError(res.status, "Could not download the issues file.");
  }
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url; a.download = `reconciliation-${period}.csv`;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
