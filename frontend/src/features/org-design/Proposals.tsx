import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ApiError } from "../../api/client";
import {
  addChange, createProposal, deleteChange, fetchComparison, fetchProposal, fetchProposals, fetchProposedStructure,
  finaliseProposal, type Comparison as CompareData, type Proposal, type ProposalSummary, type Structure,
} from "./api";
import { Comparison } from "./Comparison";
import { CHANGE_TYPES, describe, toBody } from "./model";
import { StructureNotes, StructureTable } from "./StructureTable";

const field = "mt-1 block w-full border border-line rounded px-3 py-2 bg-white text-sm";
const button = "bg-brand hover:bg-brand-hover text-white rounded px-4 py-2 text-sm disabled:opacity-60";
const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

function ChangeForm({ busy, onAdd }: { busy: boolean; onAdd: (body: Record<string, unknown>) => Promise<boolean> }) {
  const [type, setType] = useState("move_unit");
  const [values, setValues] = useState<Record<string, string>>({});
  const [invalid, setInvalid] = useState<string | null>(null);
  const def = CHANGE_TYPES[type];
  async function submit(e: FormEvent) {
    e.preventDefault();
    let body: Record<string, unknown>;
    try { body = toBody(type, values); setInvalid(null); } catch (err) { setInvalid((err as Error).message); return; }
    if (await onAdd(body)) setValues({});
  }
  return (
    <form onSubmit={submit} className="mt-3 bg-white border border-line rounded-lg p-4" aria-label="Add a change">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <label className="text-sm">Change
          <select className={field} value={type} onChange={(e) => { setType(e.target.value); setValues({}); setInvalid(null); }}>
            {Object.entries(CHANGE_TYPES).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
          </select>
        </label>
        {def.fields.map((f) => (
          <label key={f.name} className="text-sm">{f.label}{f.optional ? " (optional)" : ""}
            {f.kind === "level" || f.kind === "movable" ? (
              <select className={field} required value={values[f.name] ?? ""} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })}>
                <option value="" disabled>Choose…</option>
                {f.kind === "level" && <option value="business_unit">Business unit</option>}
                <option value="division">Division</option><option value="department">Department</option>
              </select>
            ) : (
              <input className={field} required={!f.optional} maxLength={f.kind === "ids" ? 30000 : f.kind === "name" ? 200 : 50}
                value={values[f.name] ?? ""} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
            )}
          </label>
        ))}
      </div>
      {def.help && <p className="mt-2 text-sm text-ink-2">{def.help}</p>}
      {invalid && <p role="alert" className="mt-2 text-danger text-sm">{invalid}</p>}
      <button disabled={busy} className={`mt-3 ${button}`}>Add change</button>
    </form>
  );
}

function ProposalDetail({ ref_, q, onChanged }: { ref_: string; q: { as_at: string; currency: string }; onChanged: () => void }) {
  const [p, setP] = useState<Proposal | null>(null);
  const [cmp, setCmp] = useState<CompareData | null>(null);
  const [tree, setTree] = useState<Structure | null>(null);
  const [view, setView] = useState<"compare" | "tree">("compare");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let live = true;
    setError(null);
    fetchProposal(ref_).then((d) => { if (live) setP(d); }).catch((e: unknown) => { if (live) setError(message(e, "Could not load the proposal.")); });
    return () => { live = false; };
  }, [ref_, version]);

  useEffect(() => {
    const ctl = new AbortController();
    setCmp(null); setTree(null); setError(null);
    const load = view === "compare"
      ? fetchComparison(ref_, q, ctl.signal).then((d) => { if (!ctl.signal.aborted) setCmp(d); })
      : fetchProposedStructure(ref_, q, ctl.signal).then((d) => { if (!ctl.signal.aborted) setTree(d); });
    load.catch((e: unknown) => { if (!ctl.signal.aborted) setError(message(e, "Could not compute the proposal.")); });
    return () => ctl.abort();
  }, [ref_, q, view, version]);

  const act = useCallback(async (fn: () => Promise<unknown>) => {
    setBusy(true); setError(null);
    try { await fn(); setVersion((v) => v + 1); onChanged(); return true; } catch (e) { setError(message(e, "That did not work.")); return false; } finally { setBusy(false); }
  }, [onChanged]);

  if (!p) return error ? <p role="alert" className="mt-4 text-danger">{error}</p> : <p role="status" className="mt-4 text-ink-2">Loading…</p>;
  return (
    <section className="mt-6" aria-labelledby="pr-h">
      <div className="flex flex-wrap items-baseline gap-3">
        <h2 id="pr-h" className="text-xl font-semibold">{p.name}</h2>
        <span className="text-sm text-ink-2">{p.ref} · {p.status}{p.finalised_at ? ` ${p.finalised_at.slice(0, 10)}` : ""}</span>
        {p.can_edit && <button type="button" disabled={busy} className="ml-auto text-sm underline"
          onClick={() => window.confirm("Finalise this proposal? It can no longer be changed.") && act(() => finaliseProposal(p.ref))}>Finalise</button>}
      </div>
      {p.description && <p className="mt-1 text-sm">{p.description}</p>}
      <p className="mt-1 text-sm text-ink-2">A proposal is never applied to live records. It is recomputed against the live structure on the chosen date.</p>
      <h3 className="mt-4 font-semibold">Changes ({p.changes.length})</h3>
      {p.changes.length === 0 ? <p className="text-sm text-ink-2">No changes yet.</p> : (
        <ol className="mt-1 text-sm list-decimal ml-5">
          {p.changes.map((c) => (
            <li key={c.seq}>{describe(c)}
              {p.can_edit && <button type="button" disabled={busy} className="ml-2 text-danger underline text-xs"
                aria-label={`Delete change ${c.seq}`} onClick={() => act(() => deleteChange(p.ref, c.seq))}>delete</button>}
            </li>
          ))}
        </ol>
      )}
      {p.can_edit && <ChangeForm busy={busy} onAdd={(body) => act(() => addChange(p.ref, body))} />}
      {error && <p role="alert" className="mt-2 text-danger">{error}</p>}
      <div className="mt-4 flex gap-2" role="tablist" aria-label="Proposal view">
        {(["compare", "tree"] as const).map((v) => (
          <button key={v} id={`pv-tab-${v}`} type="button" role="tab" aria-selected={view === v} aria-controls="pv-panel" onClick={() => setView(v)}
            className={`rounded px-3 py-1.5 text-sm border ${view === v ? "bg-brand text-white border-brand" : "bg-white border-line"}`}>
            {v === "compare" ? "Compare with live" : "Proposed structure"}
          </button>
        ))}
      </div>
      <div id="pv-panel" role="tabpanel" aria-labelledby={`pv-tab-${view}`}>
      {view === "compare" && (cmp ? <Comparison data={cmp} /> : !error && <p role="status" className="mt-3 text-ink-2">Computing…</p>)}
      {view === "tree" && (tree ? <><StructureTable data={tree} /><StructureNotes data={tree} /></> : !error && <p role="status" className="mt-3 text-ink-2">Computing…</p>)}
      </div>
    </section>
  );
}

export function Proposals({ canEdit, q }: { canEdit: boolean; q: { as_at: string; currency: string } }) {
  const [list, setList] = useState<ProposalSummary[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [form, setForm] = useState({ name: "", description: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const reload = useCallback(() => {
    fetchProposals().then(setList).catch((e: unknown) => setError(message(e, "Could not load proposals.")));
  }, []);
  useEffect(reload, [reload]);

  async function create(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try { const p = await createProposal(form); setForm({ name: "", description: "" }); reload(); setSelected(p.ref); }
    catch (err) { setError(message(err, "Could not create the proposal.")); }
    finally { setBusy(false); }
  }
  return (
    <div>
      {canEdit && (
        <form onSubmit={create} className="mt-3 bg-white border border-line rounded-lg p-4 flex flex-wrap gap-4 items-end" aria-label="New proposal">
          <label className="text-sm">Name<input required maxLength={200} className={field} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
          <label className="text-sm">Description<input maxLength={2000} className={`${field} w-72`} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
          <button disabled={busy} className={button}>New proposal</button>
        </form>
      )}
      {error && <p role="alert" className="mt-3 text-danger">{error}</p>}
      {list === null && !error && <p role="status" className="mt-3 text-ink-2">Loading…</p>}
      {list?.length === 0 && <p className="mt-3 text-ink-2">No proposals yet.</p>}
      {list && list.length > 0 && (
        <ul className="mt-3 bg-white border border-line rounded-lg divide-y divide-line text-sm">
          {list.map((p) => (
            <li key={p.ref}>
              <button type="button" aria-current={selected === p.ref} onClick={() => setSelected(p.ref)}
                className={`w-full text-left px-4 py-2 ${selected === p.ref ? "bg-brand-subtle" : ""}`}>
                <span className="font-medium">{p.name}</span> <span className="text-ink-2">· {p.ref} · {p.status} · {p.created_at.slice(0, 10)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {selected && <ProposalDetail key={selected} ref_={selected} q={q} onChanged={reload} />}
    </div>
  );
}
