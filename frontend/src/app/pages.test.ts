import { describe, expect, it } from "vitest";
import { canSee, firstPath, visiblePages } from "./pages";

describe("page access", () => {
  const me = { pages: [{ path: "/employees", label: "E" }, { path: "/positions", label: "P" }] };
  it("lands on the first page and knows which pages are allowed", () => {
    expect(firstPath(me)).toBe("/employees");
    expect(canSee(me, "/positions")).toBe(true);
    expect(canSee(me, "/budgets")).toBe(false);
  });
  it("has nowhere to land when no pages are assigned", () => {
    expect(firstPath({ pages: [] })).toBeNull();
    expect(visiblePages({ pages: [] })).toEqual([]);
  });
  it("drops a server page this build does not have, so nav, routes and landing agree", () => {
    const odd = { pages: [{ path: "/future-page", label: "F" }, { path: "/alerts", label: "A" }] };
    expect(visiblePages(odd).map((p) => p.path)).toEqual(["/alerts"]);
    expect(firstPath(odd)).toBe("/alerts");
    expect(canSee(odd, "/future-page")).toBe(false);
  });
});
