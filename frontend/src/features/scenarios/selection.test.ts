import { describe, expect, it } from "vitest";
import { joinIds, parseIds, toggleAll, toggleId } from "./selection";

describe("employee selection", () => {
  it("parses and de-duplicates pasted ids", () => {
    expect(parseIds("E1, E2\nE2;E3 ")).toEqual(["E1", "E2", "E3"]);
    expect(joinIds(["E1", "E2"])).toBe("E1, E2");
  });
  it("toggles one id", () => {
    expect(toggleId(["E1"], "E2")).toEqual(["E1", "E2"]);
    expect(toggleId(["E1", "E2"], "E1")).toEqual(["E2"]);
  });
  it("select-all adds the shown set, a second press removes only the shown set", () => {
    expect(toggleAll(["E9"], ["E1", "E2"])).toEqual(["E9", "E1", "E2"]);
    expect(toggleAll(["E9", "E1", "E2"], ["E1", "E2"])).toEqual(["E9"]);
    expect(toggleAll(["E1"], ["E1", "E2"])).toEqual(["E1", "E2"]);
  });
});
