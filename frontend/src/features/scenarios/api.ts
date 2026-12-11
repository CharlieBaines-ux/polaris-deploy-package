import { api, ApiError, endSessionIfExpired, getToken } from "../../api/client";

export interface ScenarioSummary {
  scenario_ref: string; family_ref: string; version: number; name: string; description: string;
  status: "draft" | "final"; confidential: boolean; start_period: string; horizon_months: number; currency: string;
  created_at: string;
}
export interface ScenarioChange { seq: number; change_type: string; period: string; params: Record<string, unknown> }
export interface Side { headcount: number; fte: string; employee_cost: string; external_cost: string; one_off: string; total: string }
export interface ScenarioResult {
  scenario_ref: string; version: number; currency: string; baseline_as_at: string;
  periods: { period: string; baseline: Side; scenario: Side; delta_total: string; budget: string | null; budget_variance: string | null }[];
  summary: {
    baseline_total: string; scenario_total: string; period_impact: string; annualised_impact: string;
    baseline_headcount_end: number; scenario_headcount_end: number; baseline_fte_end: string; scenario_fte_end: string;
    budget_total: string | null; budget_variance: string | null; one_off_total: string;
  };
  by_business_unit: { business_unit: string; baseline_annual: string; scenario_annual: string }[];
  warnings: string[]; warning_count: number; notes: string[]; fx_notes: string[];
}
export interface ScenarioDetail extends ScenarioSummary {
  owner: string | null; participants: string[]; can_edit: boolean; changes: ScenarioChange[];
  versions: { scenario_ref: string; version: number; status: string }[]; latest_result: ScenarioResult | null;
}
export interface ScenarioCreate {
  name: string; description: string; start_period: string; horizon_months: number; currency: string; confidential: boolean;
}

const json = (method: string, body?: unknown): RequestInit => ({
  method, headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body),
});
const enc = encodeURIComponent;
export const listScenarios = (signal?: AbortSignal) => api<ScenarioSummary[]>("/scenarios", { signal });
export const getScenario = (ref: string, signal?: AbortSignal) => api<ScenarioDetail>(`/scenarios/${enc(ref)}`, { signal });
export const createScenario = (body: ScenarioCreate) => api<ScenarioDetail>("/scenarios", json("POST", body));
export const addChange = (ref: string, change_type: string, period: string, params: Record<string, unknown>) =>
  api<ScenarioChange>(`/scenarios/${enc(ref)}/changes`, json("POST", { change_type, period, params }));
export async function deleteChange(ref: string, seq: number): Promise<void> {
  const token = getToken();
  const r = await fetch(`/api/v1/scenarios/${enc(ref)}/changes/${seq}`, {
    method: "DELETE", headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!r.ok) {
    endSessionIfExpired(r.status, token);
    let msg = r.statusText;
    try { const b = await r.json(); if (typeof b.detail === "string") msg = b.detail; } catch { /* not JSON */ }
    throw new ApiError(r.status, msg);
  }
}
export const runScenario = (ref: string) => api<ScenarioResult>(`/scenarios/${enc(ref)}/run`, json("POST"));
export const finaliseScenario = (ref: string) => api<ScenarioDetail>(`/scenarios/${enc(ref)}/finalise`, json("POST"));
export const newVersion = (ref: string) => api<ScenarioDetail>(`/scenarios/${enc(ref)}/versions`, json("POST"));
export const setParticipants = (ref: string, emails: string[]) =>
  api<ScenarioDetail>(`/scenarios/${enc(ref)}/participants`, json("PUT", { emails }));
