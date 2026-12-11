import { describe, expect, it } from "vitest";
import { checkSalaryRange } from "./salaryRange";

describe("checkSalaryRange", () => {
  it("accepts an ordered range and a cleared (both empty) range", () => {
    expect(checkSalaryRange("40000", "50000")).toBeNull();
    expect(checkSalaryRange("50000", "50000")).toBeNull();
    expect(checkSalaryRange("", " ")).toBeNull();
  });
  it("rejects one-sided, non-numeric, non-positive and inverted ranges", () => {
    expect(checkSalaryRange("40000", "")).toMatch(/both/i);
    expect(checkSalaryRange("", "40000")).toMatch(/both/i);
    expect(checkSalaryRange("abc", "5")).toMatch(/number/i);
    for (const bad of ["1e3", "0x10", "+5", "1,000"]) expect(checkSalaryRange(bad, "99999")).toMatch(/number/i);
    expect(checkSalaryRange("1", "1000000000000")).toMatch(/too large/i);
    expect(checkSalaryRange("0", "5")).toMatch(/greater than zero/i);
    expect(checkSalaryRange("60000", "50000")).toMatch(/exceed/i);
  });
});
