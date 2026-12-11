/** Pure helpers for the Logins & Permissions page. The server re-checks every rule. */
import type { LoginUser, RoleInfo, ScopeBody, ScopeKind, UserScope } from "./api";

export const MIN_PASSWORD = 12;
export const MAX_PASSWORD = 128;  // the server limit

export const SCOPE_KEY: Record<Exclude<ScopeKind, null>, keyof ScopeBody> = {
  business_unit: "business_unit_codes", division: "division_codes", legal_entity: "legal_entity_codes",
};
export const SCOPE_NOUN: Record<Exclude<ScopeKind, null>, string> = {
  business_unit: "business units", division: "divisions", legal_entity: "legal entities",
};
/** Reference-data slug that lists the codes a scope of this kind can hold. */
export const SCOPE_SLUG: Record<Exclude<ScopeKind, null>, string> = {
  business_unit: "business-units", division: "divisions", legal_entity: "legal-entities",
};

/** The request fields for a scope: only the field this role takes, and nothing for company-wide roles. */
export function scopeBody(kind: ScopeKind, codes: readonly string[]): ScopeBody {
  return kind ? { [SCOPE_KEY[kind]]: [...codes] } : {};
}

export function validateNewLogin(v: { email: string; password: string; role: RoleInfo | undefined; codes: readonly string[] }): string | null {
  if (!/^\S+@\S+\.\S+$/.test(v.email.trim())) return "Enter a valid email address";
  if (v.password.length > MAX_PASSWORD) return `The password can have at most ${MAX_PASSWORD} characters`;
  if (v.password.length < MIN_PASSWORD) return `The password needs at least ${MIN_PASSWORD} characters`;
  if (!v.role) return "Choose a role";
  if (v.role.scope_required && v.codes.length === 0) return `Choose at least one of the ${SCOPE_NOUN[v.role.scope_kind!]} this login manages`;
  return null;
}

export function scopeSummary(s: UserScope): string {
  const parts = [
    s.business_units.length ? `Business units: ${s.business_units.join(", ")}` : "",
    s.divisions.length ? `Divisions: ${s.divisions.join(", ")}` : "",
    s.legal_entities.length ? `Legal entities: ${s.legal_entities.join(", ")}` : "",
  ].filter(Boolean);
  return parts.join(" · ") || "Company-wide";
}

/** The codes a user holds for a role's kind of scope (used to prefill the editor). */
export function codesFor(kind: ScopeKind, s: UserScope): string[] {
  if (kind === "business_unit") return s.business_units;
  if (kind === "division") return s.divisions;
  if (kind === "legal_entity") return s.legal_entities;
  return [];
}

export function toggleCode(codes: readonly string[], code: string): string[] {
  return codes.includes(code) ? codes.filter((c) => c !== code) : [...codes, code];
}

/** Does the role change need a new scope from the person editing (its kind of scope differs)? */
export function needsNewScope(from: RoleInfo | undefined, to: RoleInfo | undefined): boolean {
  return (from?.scope_kind ?? null) !== (to?.scope_kind ?? null) && to?.scope_kind !== null && to?.scope_kind !== undefined;
}

export const roleLabel = (roles: readonly RoleInfo[], role: string) => roles.find((r) => r.role === role)?.label ?? role;

export const isLastActiveAdmin = (users: readonly LoginUser[], u: LoginUser) =>
  u.role === "admin" && u.is_active && users.filter((x) => x.role === "admin" && x.is_active).length <= 1;
