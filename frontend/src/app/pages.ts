import type { Me } from "../api/client";

/** Pages this build can show. The server lists what a login may see; a page it names that the UI does not have is
 * dropped, so the nav, the routes and the landing page always agree. */
export const IMPLEMENTED = [
  "/dashboard", "/alerts", "/employees", "/external-workforce", "/positions", "/hiring", "/budgets",
  "/organisation-design", "/administration", "/logins",
] as const;

export const visiblePages = (me: Pick<Me, "pages">) => me.pages.filter((p) => (IMPLEMENTED as readonly string[]).includes(p.path));

/** Where a login lands: the first tab it may see (null when it has none). */
export const firstPath = (me: Pick<Me, "pages">): string | null => visiblePages(me)[0]?.path ?? null;

export const canSee = (me: Pick<Me, "pages">, path: string): boolean => visiblePages(me).some((p) => p.path === path);
