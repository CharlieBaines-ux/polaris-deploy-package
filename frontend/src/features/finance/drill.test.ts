import { describe, expect, it } from "vitest";
import { activeCount, CHILD, filterParams, setValues, toggleValue } from "./drill";

describe("drill-down filters", () => {
  it("toggles several values in one dimension and drops empty dimensions", () => {
    let f = toggleValue({}, "business_unit", "BU1");
    f = toggleValue(f, "business_unit", "BU2");
    expect(f).toEqual({ business_unit: ["BU1", "BU2"] });
    f = toggleValue(toggleValue(f, "business_unit", "BU1"), "business_unit", "BU2");
    expect(f).toEqual({});
  });
  it("replaces a dimension and counts selections", () => {
    const f = setValues({ business_unit: ["BU1"], country: ["GB"] }, "business_unit", ["BU2", "BU3"]);
    expect(f).toEqual({ business_unit: ["BU2", "BU3"], country: ["GB"] });
    expect(activeCount(f)).toBe(3);
    expect(setValues(f, "country", [])).toEqual({ business_unit: ["BU2", "BU3"] });
  });
  it("sends one query parameter per selected code", () => {
    expect(filterParams({ business_unit: ["BU1", "BU2"], category: ["employee_cost"] }))
      .toEqual([["business_unit", "BU1"], ["business_unit", "BU2"], ["category", "employee_cost"]]);
  });
  it("drills business unit to division to department", () => {
    expect(CHILD.business_unit).toBe("division");
    expect(CHILD.division).toBe("department");
    expect(CHILD.department).toBeUndefined();
  });
});
