import { api, ApiError, endSessionIfExpired, getToken } from "../../api/client";

export type Level = "group" | "business_unit" | "division" | "department";
export interface Owner { employee_id: string; job_title: string | null; headcount: number }

export interface OrgNode {
  level: Level; code: string; name: string; parent_code: string | null; is_active: boolean;
  headcount: number; fte: string; cost?: string;
  approved_positions: number | null; approved_fte: string | null; vacant_fte: string | null;
  open_vacancies: number | null; vacancy_fte: string | null;
  slt_owners: Owner[]; exco_owners: Owner[]; children: OrgNode[];
}
export type UnitFigures = Omit<OrgNode, "level" | "code" | "is_active" | "children">;

export interface Skipped { seq: number; change_type: string; reason: string }
export interface Structure {
  as_at: string; tree: OrgNode; cost_available: boolean; cost_unavailable_reason: string | null;
  currency: string | null; cost_skipped_employees: number; notes: string[]; skipped_changes?: Skipped[];
  proposals_available?: boolean;
}

export interface Person {
  employee_id: string; job_title: string; grade: string; fte: string; department: string;
  manager_id: string | null; manager_in_unit: boolean; direct_reports: number;
}
export interface ReportingLines { level: Level; code: string; name: string; total: number; truncated: boolean; people: Person[]; roots: string[] }

export interface ProposalSummary { ref: string; name: string; description: string; status: "draft" | "final"; created_at: string; finalised_at: string | null }
export interface Change { seq: number; change_type: string; params: Record<string, unknown> }
export interface Proposal extends ProposalSummary { can_edit: boolean; changes: Change[] }

export type Status = "added" | "removed" | "moved" | "renamed" | "changed" | "unchanged";
export interface CompareRow { level: Level; code: string; status: Status[]; live: UnitFigures | null; proposed: UnitFigures | null }
export interface Comparison {
  ref: string; as_at: string; units: CompareRow[]; skipped_changes: Skipped[];
  totals: { live: Partial<UnitFigures>; proposed: Partial<UnitFigures> };
  cost_available: boolean; cost_unavailable_reason: string | null; currency: string | null; notes: string[];
}

const qs = (q: Record<string, string>) => new URLSearchParams(q).toString();
const P = "/org-design/proposals";
const json = (method: string, body?: unknown): RequestInit => ({
  method, headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body),
});

export const fetchStructure = (q: { as_at: string; currency: string }, signal?: AbortSignal) =>
  api<Structure>(`/org-design/structure?${qs(q)}`, { signal });
export const fetchReportingLines = (level: Level, code: string, asAt: string) =>
  api<ReportingLines>(`/org-design/structure/${level}/${encodeURIComponent(code)}/reporting-lines?${qs({ as_at: asAt })}`);

export const fetchProposals = () => api<ProposalSummary[]>(P);
export const fetchProposal = (ref: string) => api<Proposal>(`${P}/${encodeURIComponent(ref)}`);
export const createProposal = (body: { name: string; description: string }) => api<ProposalSummary>(P, json("POST", body));
export const addChange = (ref: string, body: Record<string, unknown>) =>
  api<Change>(`${P}/${encodeURIComponent(ref)}/changes`, json("POST", body));
export const finaliseProposal = (ref: string) => api<ProposalSummary>(`${P}/${encodeURIComponent(ref)}/finalise`, json("POST"));
export const fetchProposedStructure = (ref: string, q: { as_at: string; currency: string }, signal?: AbortSignal) =>
  api<Structure>(`${P}/${encodeURIComponent(ref)}/structure?${qs(q)}`, { signal });
export const fetchComparison = (ref: string, q: { as_at: string; currency: string }, signal?: AbortSignal) =>
  api<Comparison>(`${P}/${encodeURIComponent(ref)}/compare?${qs(q)}`, { signal });

/** DELETE answers 204 with no body, so it cannot go through `api` (which parses JSON). */
export async function deleteChange(ref: string, seq: number): Promise<void> {
  const token = getToken();
  const res = await fetch(`/api/v1${P}/${encodeURIComponent(ref)}/changes/${seq}`, {
    method: "DELETE", headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!res.ok) {
    endSessionIfExpired(res.status, token);
    let detail = res.statusText;
    try { const b = await res.json(); if (typeof b.detail === "string") detail = b.detail; } catch { /* non-JSON */ }
    throw new ApiError(res.status, detail);
  }
}
