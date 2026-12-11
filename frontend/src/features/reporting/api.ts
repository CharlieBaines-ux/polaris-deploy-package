import { api, ApiError, endSessionIfExpired, getToken } from "../../api/client";

export interface ParamDef { name: string; label: string; kind: "date" | "text" | "select" | "currency"; options: string[]; required: boolean }
export interface ReportDef { key: string; title: string; description: string; params: ParamDef[]; exportable: boolean }
export interface Column { key: string; label: string; type: "text" | "number" | "money" | "date" }
export interface Drill { report: string; params: Record<string, string> }
export type Row = Record<string, string | number | boolean | null | Drill> & { drill?: Drill | null };
export interface ReportTable {
  key: string; title: string; as_at: string; params: Record<string, string>; columns: Column[]; rows: Row[];
  total: number; truncated: boolean; notes: string[]; total_row: Record<string, string | number | null> | null;
}

export const fetchCatalogue = () => api<ReportDef[]>("/reports");
const qs = (params: Record<string, string>) => new URLSearchParams(Object.entries(params).filter(([, v]) => v !== ""));
export const runReport = (key: string, params: Record<string, string>, signal?: AbortSignal) =>
  api<ReportTable>(`/reports/${encodeURIComponent(key)}?${qs(params)}`, { signal });

/** Download an export: the token travels in a header, so this cannot be a plain link. */
export async function downloadReport(key: string, params: Record<string, string>, format: "csv" | "xlsx" | "pdf"): Promise<void> {
  const token = getToken();
  const res = await fetch(`/api/v1/reports/${encodeURIComponent(key)}/export?${qs({ ...params, format })}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!res.ok) {
    endSessionIfExpired(res.status, token);
    let detail = res.statusText;
    try { const b = await res.json(); if (typeof b.detail === "string") detail = b.detail; } catch { /* not JSON */ }
    throw new ApiError(res.status, detail);
  }
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") ?? "")?.[1] ?? `${key}.${format}`;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
