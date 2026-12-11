import { api } from "../../api/client";

export type ScopeKind = "business_unit" | "division" | "legal_entity" | null;
export interface RoleInfo { role: string; label: string; scope_kind: ScopeKind; scope_required: boolean; permissions: string[] }
export interface UserScope { business_units: string[]; divisions: string[]; legal_entities: string[] }
export interface LoginUser { id: string; email: string; role: string; is_active: boolean; scope: UserScope }

export type ScopeBody = Partial<{ business_unit_codes: string[]; division_codes: string[]; legal_entity_codes: string[] }>;

const json = (method: string, body: unknown): RequestInit => ({
  method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});

export const fetchRoles = () => api<RoleInfo[]>("/admin/roles");
export const fetchUsers = () => api<LoginUser[]>("/admin/users");
export const createUser = (body: { email: string; password: string; role: string } & ScopeBody) =>
  api<LoginUser>("/admin/users", json("POST", body));
export const updateUser = (id: string, body: { role?: string; is_active?: boolean } & ScopeBody) =>
  api<LoginUser>(`/admin/users/${encodeURIComponent(id)}`, json("PATCH", body));
export const resetPassword = (id: string, password: string) =>
  api<{ id: string; email: string }>(`/admin/users/${encodeURIComponent(id)}/password`, json("POST", { password }));
