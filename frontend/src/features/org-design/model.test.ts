import { describe as group, expect, it } from "vitest";
import type { CompareRow, OrgNode } from "./api";
import { delta, describe, filterCompare, keysTo, toBody, toggle, visibleRows } from "./model";

const node = (level: OrgNode["level"], code: string, children: OrgNode[] = []): OrgNode => ({
  level, code, name: code, parent_code: null, is_active: true, headcount: 0, fte: "0",
  approved_positions: null, approved_fte: null, vacant_fte: null, open_vacancies: null, vacancy_fte: null,
  slt_owners: [], exco_owners: [], children,
});
const root = node("group", "GROUP", [node("business_unit", "BU1", [node("division", "D1", [node("department", "DEP1")])]),
  node("business_unit", "BU2")]);

group("organisation tree rows", () => {
  it("shows children only under expanded nodes", () => {
    expect(visibleRows(root, new Set()).map((r) => r.node.code)).toEqual(["GROUP"]);
    const rows = visibleRows(root, new Set(["group:GROUP", "business_unit:BU1"]));
    expect(rows.map((r) => [r.node.code, r.depth])).toEqual([["GROUP", 0], ["BU1", 1], ["D1", 2], ["BU2", 1]]);
    expect(rows.find((r) => r.node.code === "BU2")?.expandable).toBe(false);
  });
  it("expands down to a level and toggles one node", () => {
    expect([...keysTo(root, "division")].sort()).toEqual(["business_unit:BU1", "business_unit:BU2", "group:GROUP"]);
    expect(toggle(new Set(["a"]), "a").has("a")).toBe(false);
    expect(toggle(new Set(), "a").has("a")).toBe(true);
  });
});

group("organisation design changes", () => {
  it("builds request bodies and refuses bad input", () => {
    expect(toBody("move_unit", { level: "department", code: "D1", parent_code: "D2" }))
      .toEqual({ change_type: "move_unit", level: "department", code: "D1", parent_code: "D2" });
    expect(toBody("move_positions", { position_ids: "P1, P2 P1", department_code: "DEP" }).position_ids).toEqual(["P1", "P2"]);
    expect(toBody("add_unit", { level: "business_unit", code: "BU9", name: "New" })).not.toHaveProperty("parent_code");
    expect(() => toBody("move_unit", { level: "department", code: "D 1", parent_code: "D2" })).toThrow(/letters/);
    expect(() => toBody("rename_unit", { level: "division", code: "D1" })).toThrow(/required/);
    expect(() => toBody("set_owner", { level: "division", code: "D1" })).toThrow(/SLT member/);
  });
  it("describes changes in words", () => {
    expect(describe({ seq: 1, change_type: "merge_unit", params: { level: "business_unit", code: "BU2", into_code: "BU1" } }))
      .toBe("Merge business unit BU2 into BU1");
  });
});

group("comparison", () => {
  const rows = [{ level: "department", code: "A", status: ["unchanged"] }, { level: "department", code: "B", status: ["moved"] }] as CompareRow[];
  it("filters unchanged units and computes deltas", () => {
    expect(filterCompare(rows, true).map((r) => r.code)).toEqual(["B"]);
    expect(filterCompare(rows, false)).toHaveLength(2);
    expect(delta("1.5", "0.5")).toBe(-1);
    expect(delta(null, "2")).toBeNull();
  });
});
