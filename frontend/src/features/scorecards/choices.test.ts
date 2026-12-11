import { describe, expect, it } from "vitest";
import { choices } from "./api";

describe("scorecard choices", () => {
  it("offers a division to an SLT member and the unit plus its divisions to whole-unit roles", () => {
    expect(choices([{ code: "BU1", name: "One", whole_unit: false, divisions: [{ code: "D1", name: "Div 1" }] }]))
      .toEqual([{ value: "BU1|D1", label: "BU1 · D1 · Div 1", business_unit: "BU1", division: "D1" }]);
    const hr = choices([{ code: "BU1", name: "One", whole_unit: true, divisions: [{ code: "D1", name: "Div 1" }, { code: "D2", name: "Div 2" }] }]);
    expect(hr.map((c) => c.value)).toEqual(["BU1", "BU1|D1", "BU1|D2"]);
    expect(hr[0].division).toBe("");
  });
});
