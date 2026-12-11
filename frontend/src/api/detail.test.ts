import { describe, expect, it } from "vitest";
import { detailMessage } from "./client";

describe("API error messages", () => {
  it("uses a string detail as is", () => expect(detailMessage("Not found", "x")).toBe("Not found"));
  it("lists validation problems without echoing the submitted value", () => {
    const body = [{ type: "string_too_long", loc: ["body", "password"], msg: "String should have at most 128 characters", input: "hunter2-secret-value" }];
    const out = detailMessage(body, "x");
    expect(out).toBe("password: String should have at most 128 characters");
    expect(out).not.toContain("hunter2");
  });
  it("falls back for anything else", () => expect(detailMessage({ odd: 1 }, "Bad Request")).toBe("Bad Request"));
});
