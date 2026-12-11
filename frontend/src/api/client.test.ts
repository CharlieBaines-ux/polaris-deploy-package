import { afterEach, describe, expect, it, vi } from "vitest";
import { api, downloadReconciliationCsv, getToken, SESSION_ENDED_EVENT, setToken } from "./client";

function respond(status: number, body: unknown) {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status })));
}

describe("api client", () => {
  afterEach(() => { vi.unstubAllGlobals(); setToken(null); });

  it("clears a stored token when the server says it is no longer valid", async () => {
    setToken("expired-token");
    respond(401, { detail: "Invalid or expired credentials" });
    await expect(api("/auth/me")).rejects.toMatchObject({ status: 401 });
    expect(getToken()).toBeNull();
  });

  it("keeps the token on a permission error", async () => {
    setToken("valid-token");
    respond(403, { detail: "Permission denied" });
    await expect(api("/admin/audit")).rejects.toMatchObject({ status: 403 });
    expect(getToken()).toBe("valid-token");
  });

  it("announces the end of the session on a 401 with a token", async () => {
    const seen = vi.fn();
    window.addEventListener(SESSION_ENDED_EVENT, seen);
    setToken("expired-token");
    respond(401, { detail: "expired" });
    await expect(api("/auth/me")).rejects.toMatchObject({ status: 401 });
    expect(seen).toHaveBeenCalledTimes(1);
    window.removeEventListener(SESSION_ENDED_EVENT, seen);
  });

  it("does not announce a session end for a failed login (401 without a token)", async () => {
    const seen = vi.fn();
    window.addEventListener(SESSION_ENDED_EVENT, seen);
    respond(401, { detail: "Incorrect email or password" });
    await expect(api("/auth/login", { method: "POST" })).rejects.toMatchObject({ status: 401 });
    expect(seen).not.toHaveBeenCalled();
    window.removeEventListener(SESSION_ENDED_EVENT, seen);
  });

  it("applies the same 401 handling to file downloads and sends no Bearer null", async () => {
    const seen = vi.fn();
    window.addEventListener(SESSION_ENDED_EVENT, seen);
    setToken("expired-token");
    respond(401, {});
    await expect(downloadReconciliationCsv("2026-10", "0")).rejects.toMatchObject({ status: 401 });
    expect(getToken()).toBeNull();
    expect(seen).toHaveBeenCalledTimes(1);
    window.removeEventListener(SESSION_ENDED_EVENT, seen);
    setToken(null);
    respond(200, {});
    await downloadReconciliationCsv("2026-10", "0").catch(() => undefined);
    const headers = (fetch as unknown as ReturnType<typeof vi.fn>).mock.calls[0][1]?.headers ?? {};
    expect(JSON.stringify(headers)).not.toContain("null");
  });
});
