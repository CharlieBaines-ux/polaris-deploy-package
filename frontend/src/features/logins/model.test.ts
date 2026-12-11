import { describe, expect, it } from "vitest";
import type { LoginUser, RoleInfo } from "./api";
import { codesFor, isLastActiveAdmin, needsNewScope, scopeBody, scopeSummary, toggleCode, validateNewLogin } from "./model";

const role = (over: Partial<RoleInfo>): RoleInfo => ({ role: "x", label: "X", scope_kind: null, scope_required: false, permissions: [], ...over });
const slt = role({ role: "slt", scope_kind: "division", scope_required: true });
const hr = role({ role: "hr" });

describe("scope request body", () => {
  it("sends only the field the role takes", () => {
    expect(scopeBody("division", ["D1"])).toEqual({ division_codes: ["D1"] });
    expect(scopeBody("legal_entity", ["E1", "E2"])).toEqual({ legal_entity_codes: ["E1", "E2"] });
    expect(scopeBody("business_unit", [])).toEqual({ business_unit_codes: [] });
    expect(scopeBody(null, ["ignored"])).toEqual({});
  });
  it("toggles codes and prefills the editor", () => {
    expect(toggleCode(["A"], "B")).toEqual(["A", "B"]);
    expect(toggleCode(["A", "B"], "A")).toEqual(["B"]);
    const s = { business_units: ["BU1"], divisions: ["D1"], legal_entities: [] };
    expect(codesFor("division", s)).toEqual(["D1"]);
    expect(codesFor(null, s)).toEqual([]);
  });
});

describe("new login validation", () => {
  const ok = { email: "a@b.co", password: "a-long-enough-pw", role: hr, codes: [] as string[] };
  it("accepts a company-wide login and requires scope where the role needs it", () => {
    expect(validateNewLogin(ok)).toBeNull();
    expect(validateNewLogin({ ...ok, role: slt })).toMatch(/divisions/);
    expect(validateNewLogin({ ...ok, role: slt, codes: ["D1"] })).toBeNull();
  });
  it("refuses a bad email, a short password and a missing role", () => {
    expect(validateNewLogin({ ...ok, email: "nope" })).toMatch(/email/);
    expect(validateNewLogin({ ...ok, password: "short" })).toMatch(/12/);
    expect(validateNewLogin({ ...ok, role: undefined })).toMatch(/role/);
  });
});

describe("display and role changes", () => {
  it("summarises scope in words", () => {
    expect(scopeSummary({ business_units: [], divisions: [], legal_entities: [] })).toBe("Company-wide");
    expect(scopeSummary({ business_units: ["BU1"], divisions: [], legal_entities: ["E1"] })).toBe("Business units: BU1 · Legal entities: E1");
  });
  it("asks for a new scope only when the new role takes a different kind", () => {
    expect(needsNewScope(slt, role({ scope_kind: "legal_entity", scope_required: true }))).toBe(true);
    expect(needsNewScope(slt, slt)).toBe(false);
    expect(needsNewScope(slt, hr)).toBe(false); // company-wide: nothing to choose
  });
  it("spots the last active administrator", () => {
    const u = (id: string, r: string, a = true): LoginUser => ({ id, email: id, role: r, is_active: a, scope: { business_units: [], divisions: [], legal_entities: [] } });
    expect(isLastActiveAdmin([u("a", "admin"), u("b", "hr")], u("a", "admin"))).toBe(true);
    expect(isLastActiveAdmin([u("a", "admin"), u("c", "admin")], u("a", "admin"))).toBe(false);
    expect(isLastActiveAdmin([u("a", "admin"), u("c", "admin", false)], u("a", "admin"))).toBe(true);
  });
});
