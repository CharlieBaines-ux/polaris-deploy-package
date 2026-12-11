import { useEffect, useState } from "react";
import { fetchEmployees, type EmployeeRow } from "../../api/client";
import { joinIds, parseIds, toggleAll, toggleId } from "./selection";

const field = "block w-full border border-line rounded px-3 py-2 bg-white text-sm";
const PAGE = 200;

/** Review a team (everyone under a leader) or search the register, and tick any number of people. */
export function TeamPicker({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) {
  const [leader, setLeader] = useState("");
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<EmployeeRow[]>([]);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(false);
  const selected = parseIds(value);

  useEffect(() => {
    if (!open) return;
    let live = true;
    setLoading(true);
    const t = setTimeout(() => {
      fetchEmployees({ asAt: new Date().toISOString().slice(0, 10), q, offset: 0, limit: PAGE, teamOf: leader.trim() || undefined })
        .then((p) => { if (live) { setRows(p.items); setTotal(p.total); setError(null); } })
        .catch((e: Error) => { if (live) { setRows([]); setTotal(0); setError(e.message); } })
        .finally(() => { if (live) setLoading(false); });
    }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [open, q, leader]);

  const shown = rows.map((r) => r.employee_id);
  const allShown = shown.length > 0 && shown.every((s) => selected.includes(s));

  return (
    <fieldset className="sm:col-span-2 border border-line rounded p-3">
      <legend className="text-sm px-1">{label}</legend>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm" aria-live="polite">{selected.length} selected</span>
        <button type="button" className="text-sm underline" onClick={() => setOpen(!open)} aria-expanded={open}>
          {open ? "Hide team picker" : "Pick from team / register"}
        </button>
        {selected.length > 0 && <button type="button" className="text-sm underline" onClick={() => onChange("")}>Clear</button>}
      </div>
      {open && (
        <div className="mt-2">
          <div className="grid gap-2 sm:grid-cols-2">
            <label className="text-sm">Team of (leader's employee id)
              <input className={field} value={leader} placeholder="leave empty for everyone" onChange={(e) => setLeader(e.target.value)} /></label>
            <label className="text-sm">Search id or title
              <input className={field} value={q} onChange={(e) => setQ(e.target.value)} /></label>
          </div>
          {error && <p role="alert" className="mt-2 text-danger text-sm">{error}</p>}
          <div className="mt-2 max-h-64 overflow-auto border border-line rounded">
            <table className="w-full text-sm">
              <thead className="bg-surface-muted text-left text-ink-2 sticky top-0"><tr>
                <th scope="col" className="px-3 py-2 w-10">
                  <input type="checkbox" aria-label="Select all shown" checked={allShown} disabled={!shown.length}
                    onChange={() => onChange(joinIds(toggleAll(selected, shown)))} /></th>
                {["Employee", "Title", "Grade", "Unit / department"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}
              </tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.employee_id} className="border-t border-line">
                    <td className="px-3 py-1"><input type="checkbox" aria-label={`Select ${r.employee_id}`} checked={selected.includes(r.employee_id)}
                      onChange={() => onChange(joinIds(toggleId(selected, r.employee_id)))} /></td>
                    <td className="px-3 py-1">{r.employee_id}</td><td className="px-3 py-1">{r.job_title}</td>
                    <td className="px-3 py-1">{r.grade}</td><td className="px-3 py-1">{r.business_unit} / {r.department}</td>
                  </tr>))}
                {!rows.length && !loading && <tr><td colSpan={5} className="px-3 py-3 text-ink-2">No people found.</td></tr>}
              </tbody>
            </table>
          </div>
          <p className="mt-1 text-xs text-ink-2">{loading ? "Loading…" : `Showing ${rows.length} of ${total}${total > rows.length ? " — narrow with search or a leader" : ""}`}</p>
        </div>)}
      <label className="mt-2 block text-sm">Selected ids (you can also paste ids)
        <textarea className={field} rows={2} value={value} onChange={(e) => onChange(e.target.value)} /></label>
    </fieldset>
  );
}
