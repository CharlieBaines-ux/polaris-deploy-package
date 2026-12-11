import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { ApiError, fetchCostCurrencies } from "../../api/client";
import { useAuth } from "../auth/AuthContext";
import {
  addChange, createScenario, deleteChange, finaliseScenario, getScenario, listScenarios, newVersion, runScenario,
  setParticipants, type ScenarioDetail, type ScenarioResult, type ScenarioSummary,
} from "./api";
import { ChangeForm } from "./ChangeForm";
import { CHANGE_TYPES, describe } from "./changeTypes";
import { ScenarioResults } from "./ScenarioResults";

const field = "mt-1 block border border-line rounded px-3 py-2 bg-white text-sm";
const btn = "rounded border border-line bg-white px-3 py-2 text-sm hover:bg-surface-muted disabled:opacity-50";
const primary = "bg-brand hover:bg-brand-hover text-white rounded px-4 py-2 text-sm disabled:opacity-60";
const msg = (e: unknown) => (e instanceof ApiError ? e.message : e instanceof Error ? e.message : "That did not work.");
const nextMonth = () => { const d = new Date(); d.setDate(1); d.setMonth(d.getMonth() + 1); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`; };

function periodsOf(start: string, n: number): string[] {
  const [y, m] = start.split("-").map(Number);
  return Array.from({ length: n }, (_, i) => { const t = y * 12 + (m - 1) + i; return `${Math.floor(t / 12)}-${String((t % 12) + 1).padStart(2, "0")}`; });
}

function CreateForm({ onCreated }: { onCreated: (ref: string) => void }) {
  const [currencies, setCurrencies] = useState<string[]>(["USD"]);
  const [form, setForm] = useState({ name: "", description: "", start_period: nextMonth(), horizon_months: 12, currency: "USD", confidential: false });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const touched = useRef(false);
  useEffect(() => {
    const ctl = { live: true };
    fetchCostCurrencies().then((c) => {
      if (!ctl.live) return;
      setCurrencies(c.allowed);
      if (!touched.current) setForm((f) => ({ ...f, currency: c.default }));
    }).catch(() => { /* keep USD */ });
    return () => { ctl.live = false; };
  }, []);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const created = await createScenario(form);
      setForm((f) => ({ ...f, name: "", description: "", confidential: false }));
      onCreated(created.scenario_ref);
    } catch (err) { setError(msg(err)); } finally { setBusy(false); }
  }
  return (
    <form onSubmit={submit} className="mt-3 bg-white border border-line rounded-lg p-4 flex flex-wrap gap-4 items-end" aria-label="New scenario">
      <label className="text-sm">Name<input required maxLength={200} className={field} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
      <label className="text-sm">Description<input maxLength={2000} className={`${field} w-64`} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
      <label className="text-sm">First month<input type="month" required className={field} value={form.start_period} onChange={(e) => setForm({ ...form, start_period: e.target.value })} /></label>
      <label className="text-sm">Months<select className={field} value={form.horizon_months} onChange={(e) => setForm({ ...form, horizon_months: Number(e.target.value) })}>
        {Array.from({ length: 13 }, (_, i) => 12 + i).map((n) => <option key={n} value={n}>{n}</option>)}</select></label>
      <label className="text-sm">Currency<select className={field} value={form.currency} onChange={(e) => { touched.current = true; setForm({ ...form, currency: e.target.value }); }}>
        {currencies.map((c) => <option key={c}>{c}</option>)}</select></label>
      <label className="text-sm flex items-center gap-2 pb-2"><input type="checkbox" checked={form.confidential} onChange={(e) => setForm({ ...form, confidential: e.target.checked })} />Confidential (named participants only)</label>
      <button disabled={busy} className={primary}>Create scenario</button>
      {error && <p role="alert" className="w-full text-danger text-sm">{error}</p>}
    </form>
  );
}

function Detail({ refId, canEdit, me, onOpen, onChanged }: {
  refId: string; canEdit: boolean; me: string | undefined; onOpen: (ref: string) => void; onChanged: () => void;
}) {
  const [sc, setSc] = useState<ScenarioDetail | null>(null);
  const [result, setResult] = useState<ScenarioResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);
  const [emails, setEmails] = useState("");
  const reload = useCallback(() => setTick((t) => t + 1), []);
  const seeded = useRef(false);
  const runGen = useRef(0);
  const inflight = useRef(false);

  useEffect(() => {
    const ctl = new AbortController();
    const gen = runGen.current;
    getScenario(refId, ctl.signal).then((d) => {
      if (ctl.signal.aborted) return;
      setSc(d); setError(null);
      if (gen === runGen.current) setResult(d.latest_result);  // a run finished meanwhile: keep its fresher result
      if (!seeded.current) { setEmails(d.participants.join(", ")); seeded.current = true; }
    }).catch((e: unknown) => { if (!ctl.signal.aborted) setError(msg(e)); });
    return () => ctl.abort();
  }, [refId, tick]);

  const act = async (fn: () => Promise<unknown>) => {
    if (inflight.current) return false;
    inflight.current = true;
    setBusy(true); setError(null);
    try { await fn(); return true; } catch (e) { setError(msg(e)); return false; } finally { inflight.current = false; setBusy(false); }
  };
  const periods = useMemo(() => (sc ? periodsOf(sc.start_period, sc.horizon_months) : []), [sc]);
  if (!sc) return error
    ? <p role="alert" className="mt-4 text-danger">{error} <button type="button" className="underline" onClick={reload}>Retry</button></p>
    : <p className="mt-4 text-ink-2" role="status">Loading…</p>;
  const editable = canEdit && sc.can_edit;
  const draft = editable && sc.status === "draft";

  return (
    <section className="mt-6" aria-labelledby="sc-h">
      <div className="flex flex-wrap items-baseline gap-3">
        <h2 id="sc-h" className="text-xl font-semibold">{sc.name}</h2>
        <span className="text-sm text-ink-2">{sc.scenario_ref} · v{sc.version} · {sc.status}{sc.confidential ? " · confidential" : ""} · {sc.start_period} + {sc.horizon_months} months · {sc.currency}</span>
      </div>
      {sc.description && <p className="mt-1 text-sm">{sc.description}</p>}
      <p className="mt-1 text-xs text-ink-2">Owner {sc.owner ?? "—"}{sc.participants.length ? ` · participants: ${sc.participants.join(", ")}` : ""}. Scenarios never change live records.</p>
      {sc.versions.length > 1 && (
        <nav aria-label="Versions" className="mt-2 flex flex-wrap gap-2 text-sm">
          {sc.versions.map((v) => (
            <button key={v.scenario_ref} type="button" onClick={() => onOpen(v.scenario_ref)} aria-current={v.scenario_ref === sc.scenario_ref ? "page" : undefined}
              className={`rounded border px-2 py-1 ${v.scenario_ref === sc.scenario_ref ? "border-brand text-brand" : "border-line"}`}>
              v{v.version} ({v.status})</button>))}
        </nav>)}

      {error && <p role="alert" className="mt-3 text-danger text-sm">{error} <button type="button" className="underline" onClick={reload}>Reload</button></p>}

      <div className="mt-4 flex flex-wrap gap-2">
        {editable && <button className={primary} disabled={busy} onClick={() => act(async () => { runGen.current += 1; setResult(await runScenario(sc.scenario_ref)); })}>Run scenario</button>}
        {draft && <button className={btn} disabled={busy} onClick={() => act(async () => { if (window.confirm("Finalise this version? It cannot be changed afterwards.")) { await finaliseScenario(sc.scenario_ref); reload(); onChanged(); } })}>Finalise version</button>}
        {editable && <button className={btn} disabled={busy} onClick={() => act(async () => onOpen((await newVersion(sc.scenario_ref)).scenario_ref))}>New version from this</button>}
      </div>

      <h3 className="mt-6 font-semibold">Changes ({sc.changes.length})</h3>
      {sc.changes.length === 0 ? <p className="mt-1 text-sm text-ink-2">No changes yet — the result equals the baseline.</p> : (
        <ol className="mt-2 space-y-1 text-sm">
          {sc.changes.map((c) => (
            <li key={c.seq} className="flex flex-wrap items-center gap-2 bg-white border border-line rounded px-3 py-2">
              <span className="font-medium">{c.seq}. {CHANGE_TYPES[c.change_type]?.label ?? c.change_type}</span>
              <span className="text-ink-2">from {c.period}</span><span>{describe(c.change_type, c.params)}</span>
              {draft && <button className="ml-auto text-danger underline text-xs" disabled={busy}
                aria-label={`Remove change ${c.seq}`} onClick={() => act(async () => { await deleteChange(sc.scenario_ref, c.seq); reload(); })}>Remove</button>}
            </li>))}
        </ol>)}
      {draft && <ChangeForm periods={periods} busy={busy}
        onAdd={(t, p, params) => act(async () => { await addChange(sc.scenario_ref, t, p, params); reload(); })} />}
      {draft && result && <p className="mt-2 text-xs text-ink-2">Results are from the last run; run again after changing the plan.</p>}

      {canEdit && sc.owner === me && sc.confidential && (
        <form className="mt-4 flex flex-wrap gap-2 items-end" onSubmit={(e) => {
          e.preventDefault();
          act(async () => { await setParticipants(sc.scenario_ref, emails.split(/[\s,;]+/).filter(Boolean)); reload(); });
        }}>
          <label className="text-sm">Named participants (emails; owner only)
            <input className={`${field} w-96`} value={emails} onChange={(e) => setEmails(e.target.value)} /></label>
          <button className={btn} disabled={busy}>Save participants</button>
        </form>)}

      {result ? <ScenarioResults r={result} /> : <p className="mt-6 text-sm text-ink-2">Not run yet.</p>}
    </section>
  );
}

export function ScenarioPage() {
  const { me } = useAuth();
  const canEdit = !!me?.permissions.includes("scenario:edit");
  const canView = !!me?.permissions.includes("scenario:view");
  const [params, setParams] = useSearchParams();
  const selected = params.get("ref");
  const [list, setList] = useState<ScenarioSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const open = useCallback((ref: string) => { setParams({ ref }); setTick((t) => t + 1); }, [setParams]);

  useEffect(() => {
    if (!canView) return;
    const ctl = new AbortController();
    listScenarios(ctl.signal).then((l) => { if (!ctl.signal.aborted) { setList(l); setError(null); } })
      .catch((e: unknown) => { if (!ctl.signal.aborted) setError(msg(e)); });
    return () => ctl.abort();
  }, [canView, tick]);

  if (!canView) return <section><h2 className="text-xl font-semibold">Scenario planning</h2><p className="mt-2 text-ink-2">Your role cannot view scenarios.</p></section>;
  return (
    <section>
      <h2 className="text-xl font-semibold">Scenario planning</h2>
      <p className="mt-1 text-sm text-ink-2 max-w-3xl">Model headcount, salary, FTE, organisation, country and contractor changes against today&rsquo;s workforce,
        and compare cost, headcount and budget. Nothing here changes live records.</p>
      {canEdit && <CreateForm onCreated={open} />}
      {error && <p role="alert" className="mt-3 text-danger">{error}</p>}
      {list && (list.length === 0 ? <p className="mt-4 text-ink-2">No scenarios yet.</p> : (
        <div className="mt-4 overflow-x-auto bg-white border border-line rounded-lg">
          <table className="w-full text-sm">
            <caption className="sr-only">Scenarios</caption>
            <thead className="text-left text-ink-2"><tr>{["Scenario", "Name", "Version", "Status", "Horizon", "Currency"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
            <tbody>{list.map((s) => (
              <tr key={s.scenario_ref} aria-current={s.scenario_ref === selected ? "true" : undefined}
                className={`border-t border-line ${s.scenario_ref === selected ? "bg-surface-muted" : ""}`}>
                <td className="px-3 py-2"><button type="button" className="text-brand underline" onClick={() => open(s.scenario_ref)}>{s.scenario_ref}</button></td>
                <td className="px-3 py-2">{s.name}{s.confidential && <span className="ml-2 text-xs text-ink-2">(confidential)</span>}</td>
                <td className="px-3 py-2">v{s.version}</td><td className="px-3 py-2">{s.status}</td>
                <td className="px-3 py-2">{s.start_period} · {s.horizon_months}m</td><td className="px-3 py-2">{s.currency}</td>
              </tr>))}</tbody>
          </table>
        </div>))}
      {selected && <Detail key={selected} refId={selected} canEdit={canEdit} me={me?.email} onOpen={open}
        onChanged={() => setTick((t) => t + 1)} />}
    </section>
  );
}
