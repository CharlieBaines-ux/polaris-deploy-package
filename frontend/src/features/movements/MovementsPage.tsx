import { useEffect, useState } from "react";
import {
  cancelMovement, createMovement, fetchMovements, recordLeaver, recordNotice, submitMovement, type MovementRow,
} from "../../api/client";
import { useAuth } from "../auth/AuthContext";
import { useAction } from "../recruitment/useAction";

const field = "mt-1 block border border-line rounded px-3 py-2 bg-white text-sm";
const btn = "rounded border border-line bg-white px-2 py-1 text-sm hover:bg-surface-muted disabled:opacity-50";
const ASSIGN = [["grade", "Grade"], ["job_title", "Job title"], ["cost_centre", "Cost centre"], ["department", "Department"],
  ["manager_employee_id", "Manager (employee ID)"], ["position_id", "Position ID"]] as const;

type Kind = "assignment" | "capacity" | "compensation";
const INIT_F = { employee_id: "", kind: "assignment" as Kind, effective_from: "", reason: "" };
const INIT_PAY = { base_salary: "", currency_code: "GBP" };

function MovementForm({ run, busy, canPay, setNote }: { run: (f: () => Promise<unknown>) => void; busy: boolean; canPay: boolean; setNote: (n: string | null) => void }) {
  const [f, setF] = useState(INIT_F);
  const [assign, setAssign] = useState<Record<string, string>>({});
  const [fte, setFte] = useState("");
  const [pay, setPay] = useState(INIT_PAY);
  const [problem, setProblem] = useState<string | null>(null);
  const change = (): Record<string, string> => f.kind === "capacity" ? { fte: fte.trim() }
    : f.kind === "compensation" ? { base_salary: pay.base_salary.trim(), currency_code: pay.currency_code.trim() }
    : Object.fromEntries(Object.entries(assign).map(([k, v]) => [k, v.trim()]).filter(([, v]) => v !== ""));
  const save = () => {
    const payload = change();
    if (f.kind === "assignment" && Object.keys(payload).length === 0) { setProblem("Enter at least one field to change."); return; }
    setProblem(null); setNote(null);
    run(async () => {
      const m = await createMovement({ ...f, employee_id: f.employee_id.trim(), reason: f.reason.trim(), change: payload });
      setNote(`Draft ${m.movement_ref} saved. Submit it for approval from the table below.`);
      setF(INIT_F); setAssign({}); setFte(""); setPay(INIT_PAY);
    });
  };
  return (
    <form aria-label="Raise a movement" className="mt-4 bg-white border border-line rounded-lg p-4 grid gap-3 grid-cols-2 md:grid-cols-4 items-end"
      onSubmit={(e) => { e.preventDefault(); save(); }}>
      <label className="text-sm">Employee ID<input required className={field} value={f.employee_id} onChange={(e) => setF({ ...f, employee_id: e.target.value })} /></label>
      <label className="text-sm">Type<select className={field} value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value as Kind })}>
        <option value="assignment">Organisation / role / position</option><option value="capacity">FTE</option>{canPay && <option value="compensation">Salary</option>}</select></label>
      <label className="text-sm">Effective from<input required type="date" className={field} value={f.effective_from} onChange={(e) => setF({ ...f, effective_from: e.target.value })} /></label>
      <label className="text-sm">Reason<input required className={field} value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></label>
      {f.kind === "assignment" && ASSIGN.map(([k, label]) => (
        <label key={k} className="text-sm">{label}<input className={field} placeholder="unchanged" value={assign[k] ?? ""} onChange={(e) => setAssign({ ...assign, [k]: e.target.value })} /></label>))}
      {f.kind === "capacity" && <label className="text-sm">New FTE<input required className={field} value={fte} onChange={(e) => setFte(e.target.value)} /></label>}
      {f.kind === "compensation" && <>
        <label className="text-sm">New annual FTE salary<input required className={field} value={pay.base_salary} onChange={(e) => setPay({ ...pay, base_salary: e.target.value })} /></label>
        <label className="text-sm">Currency<input required maxLength={3} className={field} value={pay.currency_code} onChange={(e) => setPay({ ...pay, currency_code: e.target.value.toUpperCase() })} /></label></>}
      <button className={btn + " h-10"} disabled={busy}>Save draft</button>
      {problem && <p role="alert" className="col-span-full text-sm text-danger">{problem}</p>}
    </form>
  );
}

const INIT_L = { employee: "", date: "", outcome: "vacant", reason: "", replacement: false };

function LeaverForms({ run, busy, canClose, canReplace, setNote }: { run: (f: () => Promise<unknown>) => void; busy: boolean; canClose: boolean; canReplace: boolean; setNote: (n: string | null) => void }) {
  const [n, setN] = useState({ employee: "", date: "" });
  const [l, setL] = useState(INIT_L);
  return (
    <div className="mt-4 grid gap-4 md:grid-cols-2">
      <form aria-label="Record notice" className="bg-white border border-line rounded-lg p-4 flex flex-wrap gap-3 items-end"
        onSubmit={(e) => { e.preventDefault(); setNote(null); run(async () => { await recordNotice(n.employee.trim(), n.date); setNote(`Notice recorded for ${n.employee.trim()}.`); setN({ employee: "", date: "" }); }); }}>
        <label className="text-sm">Employee ID<input required className={field} value={n.employee} onChange={(e) => setN({ ...n, employee: e.target.value })} /></label>
        <label className="text-sm">Expected leave date<input required type="date" className={field} value={n.date} onChange={(e) => setN({ ...n, date: e.target.value })} /></label>
        <button className={btn + " h-10"} disabled={busy}>Record notice</button>
      </form>
      <form aria-label="Record leaver" className="bg-white border border-line rounded-lg p-4 flex flex-wrap gap-3 items-end"
        onSubmit={(e) => { e.preventDefault(); setNote(null); run(async () => {
          const r = await recordLeaver(l.employee.trim(), { actual_last_working_date: l.date, position_outcome: l.outcome,
            outcome_reason: l.outcome === "vacant" ? undefined : l.reason.trim() || undefined, replacement_request: l.outcome === "vacant" && l.replacement });
          setNote(`Leaver recorded for ${l.employee.trim()}.${r?.replacement_vacancy_ref ? ` Replacement vacancy ${r.replacement_vacancy_ref} opened.` : ""}`);
          setL(INIT_L); }); }}>
        <label className="text-sm">Employee ID<input required className={field} value={l.employee} onChange={(e) => setL({ ...l, employee: e.target.value })} /></label>
        <label className="text-sm">Last working day<input required type="date" className={field} value={l.date} onChange={(e) => setL({ ...l, date: e.target.value })} /></label>
        <label className="text-sm">Seat afterwards<select className={field} value={l.outcome} onChange={(e) => setL({ ...l, outcome: e.target.value, replacement: false, reason: e.target.value === "vacant" ? "" : l.reason })}>
          <option value="vacant">Vacant</option>{canClose && <><option value="frozen">Frozen</option><option value="closed">Closed</option></>}</select></label>
        {l.outcome !== "vacant" && <label className="text-sm">Reason<input required className={field} value={l.reason} onChange={(e) => setL({ ...l, reason: e.target.value })} /></label>}
        {l.outcome === "vacant" && canReplace && <label className="text-sm flex items-center gap-2 mt-6"><input type="checkbox" checked={l.replacement} onChange={(e) => setL({ ...l, replacement: e.target.checked })} />Request a replacement</label>}
        <button className={btn + " h-10"} disabled={busy}>Record leaver</button>
      </form>
    </div>
  );
}

export function MovementsPage() {
  const { me } = useAuth();
  const can = (p: string) => !!me?.permissions.includes(p);
  const [rows, setRows] = useState<MovementRow[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let ignore = false;
    fetchMovements().then((r) => { if (!ignore) { setRows(r); setLoadError(null); } })
      .catch(() => { if (!ignore) setLoadError("Could not load movements."); });
    return () => { ignore = true; };
  }, [tick]);
  const { error, busy, run } = useAction(() => setTick((n) => n + 1));
  const edit = can("employee:edit");
  return (
    <section>
      <h2 className="text-xl font-semibold">Leavers &amp; movements</h2>
      <p className="mt-1 text-sm text-ink-2">Movements change the employee record only once approved. If no movement approval policy is configured, an administrator must set one before a movement can be submitted.</p>
      <p role="status" className="mt-3 text-sm text-success">{note}</p>
      {(error || loadError) && <p role="alert" className="mt-3 text-danger">{error ?? loadError}</p>}
      {edit && <><h2 className="mt-6 text-lg font-semibold">Leavers</h2><LeaverForms run={run} busy={busy} canClose={can("position:approve")} canReplace={can("recruitment:edit")} setNote={setNote} />
        <h2 className="mt-6 text-lg font-semibold">Raise a movement</h2><MovementForm run={run} busy={busy} canPay={can("compensation:edit")} setNote={setNote} /></>}
      <h2 className="mt-6 text-lg font-semibold">Movements</h2>
      <div className="mt-2 overflow-x-auto bg-white border border-line rounded-lg">
        <table className="w-full text-sm">
          <caption className="sr-only">Employee movements</caption>
          <thead className="bg-surface-muted text-left text-ink-2"><tr>{["Movement", "Employee", "Type", "Effective", "Change", "Status", ""].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
          <tbody>
            {rows === null && <tr><td colSpan={7} className="px-3 py-6 text-center text-ink-2">{loadError ?? "Loading…"}</td></tr>}
            {rows?.length === 0 && <tr><td colSpan={7} className="px-3 py-6 text-center text-ink-2">No movements.</td></tr>}
            {rows?.map((m) => (
              <tr key={m.movement_ref} className="border-t border-line align-top">
                <th scope="row" className="px-3 py-2 text-left font-medium">{m.movement_ref}</th>
                <td className="px-3 py-2">{m.employee_id}</td><td className="px-3 py-2">{m.kind}</td><td className="px-3 py-2">{m.effective_from}</td>
                <td className="px-3 py-2">{m.change ? Object.entries(m.change).map(([k, v]) => `${k}: ${v}`).join(", ") : "restricted"}</td>
                <td className="px-3 py-2">{m.status.replace("_", " ")}</td>
                <td className="px-3 py-2">{edit && m.status === "draft" && <div className="flex gap-1">
                  <button className={btn} disabled={busy} aria-label={`Submit ${m.movement_ref} for approval`} onClick={() => { setNote(null); run(async () => { await submitMovement(m.movement_ref); setNote(`${m.movement_ref} submitted for approval.`); }); }}>Submit</button>
                  <button className={btn} disabled={busy} aria-label={`Cancel ${m.movement_ref}`} onClick={() => { setNote(null); run(async () => { await cancelMovement(m.movement_ref); setNote(`${m.movement_ref} cancelled.`); }); }}>Cancel</button></div>}</td>
              </tr>))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
