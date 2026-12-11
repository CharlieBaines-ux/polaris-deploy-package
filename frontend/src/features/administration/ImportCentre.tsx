import { useState, type FormEvent } from "react";
import { ApiError, commitImport, previewImport, type ImportJob } from "../../api/client";
import { useAuth } from "../auth/AuthContext";

export function ImportCentre({ embedded = false }: { embedded?: boolean }) {
  const { me } = useAuth();
  const has = (perm: string) => !!me?.permissions.includes(perm);
  const canFinance = has("budget:edit");
  const options = [
    ...(has("import") ? [["employees", "HR · Employee records"], ["positions", "HR · Positions"]] : []),
    ...(canFinance ? [["finance_payroll", "Finance · Monthly payroll costs (base + on-top)"]] : []),
    ...(has("cost:override") ? [["hr_cost_components", "HR file · On-top cost components (annual, by employee id)"]] : []),
    ...(has("fx:edit") ? [["fx_rates", "Finance · Monthly FX rates"]] : []),
    ...(canFinance ? [["budget_lines", "Finance · Budget lines (into a draft budget)"], ["actuals", "Finance · Actual costs"]] : []),
  ];
  const [picked, setType] = useState("");
  const type = options.some(([v]) => v === picked) ? picked : (options[0]?.[0] ?? "");
  const [job, setJob] = useState<ImportJob | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run<T>(fn: () => Promise<T>, ok: (v: T) => void) {
    setBusy(true); setError(null);
    try { ok(await fn()); } catch (e) { setError(e instanceof ApiError ? e.message : "Request failed."); }
    finally { setBusy(false); }
  }
  function onUpload(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const file = new FormData(e.currentTarget).get("file");
    if (file instanceof File && file.size > 0) run(() => previewImport(type, file), setJob);
  }

  if (options.length === 0) return <p className="mt-2 text-sm text-ink-2">Your role cannot load data files.</p>;
  return (
    <section>
      {embedded ? <h3 className="text-base font-semibold">Import centre</h3> : <h1 className="text-2xl font-semibold">Administration · Import centre</h1>}
      <form onSubmit={onUpload} className="mt-4 flex flex-wrap gap-4 items-end bg-white border border-line rounded-lg p-4">
        <label className="text-sm">Import type
          <select value={type} disabled={busy} onChange={(e) => { setType(e.target.value); setJob(null); }}
            className="mt-1 block border border-line rounded px-3 py-2">
            {options.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
          </select>
        </label>
        <label className="text-sm">File (.csv or .xlsx)
          <input name="file" type="file" accept=".csv,.xlsx" required className="mt-1 block text-sm" />
        </label>
        <button disabled={busy} className="bg-brand hover:bg-brand-hover text-white rounded px-4 py-2 disabled:opacity-60">Validate</button>
        <button type="button" disabled={busy} className="text-brand underline text-sm disabled:opacity-60" onClick={() => {
          run(async () => {
            const { endSessionIfExpired, getToken } = await import("../../api/client");
            const token = getToken();
            const r = await fetch(`/api/v1/imports/${type}/template`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
            if (!r.ok) endSessionIfExpired(r.status, token);
            if (!r.ok) throw new ApiError(r.status, r.status === 403 ? "You may not download this template." : "Could not download the template.");
            return r.blob();
          }, (b) => { const u = URL.createObjectURL(b); const a = document.createElement("a"); a.href = u; a.download = `${type}-template.csv`; document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(u), 1000); });
        }}>Download template</button>
      </form>

      {error && <p role="alert" className="mt-4 text-danger">{error}</p>}
      {job && (
        <div className="mt-4 bg-white border border-line rounded-lg p-4">
          <p><strong>{job.filename}</strong> ({options.find(([v]) => v === job.import_type)?.[1] ?? job.import_type}) — {job.row_count} rows, {job.error_count} errors · status: {job.status}</p>
          {job.error_count > 0 && (
            <table className="mt-3 text-sm w-full">
              <thead className="text-left text-ink-2"><tr><th className="pr-3">Row</th><th className="pr-3">Field</th><th>Message</th></tr></thead>
              <tbody>{job.errors.map((e, i) => <tr key={i} className="border-t border-line"><td className="pr-3">{e.row}</td><td className="pr-3">{e.field ?? "—"}</td><td>{e.message}</td></tr>)}</tbody>
            </table>)}
          {!!job.warnings?.length && (
            <div className="mt-3" role="status">
              <p className="font-medium text-ink-2">{job.warnings.length} warning{job.warnings.length === 1 ? "" : "s"} (the file can still be loaded)</p>
              <ul className="mt-1 text-sm list-disc pl-5">{job.warnings.map((w, i) => <li key={i}>Row {w.row}: {w.message}</li>)}</ul>
            </div>)}
          {job.status === "previewed" && job.error_count === 0 && (
            <button disabled={busy} onClick={() => run(() => commitImport(job.job_id), setJob)}
              className="mt-3 bg-brand hover:bg-brand-hover text-white rounded px-4 py-2 disabled:opacity-60">
              Confirm and import {job.row_count} rows
            </button>)}
          {job.status === "committed" && <p className="mt-3 text-success">Import committed.</p>}
        </div>)}
    </section>
  );
}
