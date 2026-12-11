import { useEffect, useState, type FormEvent } from "react";
import { checkSalaryRange } from "./salaryRange";
import {
  acceptOffer, cancelVacancy, declineOffer, fetchVacancies, fetchVacancy, openVacancy,
  fetchPositions, raiseVacancyOffer, setVacancySalaryRange, type PositionRow, type RaiseOfferBody, type Vacancy,
} from "../../api/client";
import { useAuth } from "../auth/AuthContext";
import { askReason, useAction } from "./useAction";

const field = "mt-1 block border border-line rounded px-3 py-2 bg-white text-sm";
const btn = "rounded border border-line bg-white px-2 py-1 text-sm hover:bg-surface-muted disabled:opacity-50";
const label = (s: string) => s.replace(/_/g, " ");

function OfferForm({ onDone, busy }: { onDone: (name: string, b: RaiseOfferBody) => void; busy: boolean }) {
  const [name, setName] = useState("");
  const [f, setF] = useState<RaiseOfferBody>({ proposed_salary: "", currency_code: "GBP", contract_type: "permanent", start_date: "", bonus_target: "0", benefits_cost: "0" });
  const set = (k: keyof RaiseOfferBody, v: string) => setF((prev) => ({ ...prev, [k]: v }));
  const submit = (e: FormEvent) => { e.preventDefault(); onDone(name.trim(), { ...f, final_salary: f.final_salary || undefined }); };
  return (
    <form onSubmit={submit} className="mt-2 grid gap-2 grid-cols-2 md:grid-cols-4 items-end" aria-label="Raise an offer">
      <label className="text-sm md:col-span-2">Person's name<input required className={field + " w-full"} value={name} onChange={(e) => setName(e.target.value)} /></label>
      <label className="text-sm">Salary (FTE, annual)<input required className={field + " w-full"} value={f.proposed_salary} onChange={(e) => set("proposed_salary", e.target.value)} /></label>
      <label className="text-sm">Final salary (if agreed)<input className={field + " w-full"} value={f.final_salary ?? ""} onChange={(e) => set("final_salary", e.target.value)} /></label>
      <label className="text-sm">Currency<input required maxLength={3} className={field + " w-full"} value={f.currency_code} onChange={(e) => set("currency_code", e.target.value.toUpperCase())} /></label>
      <label className="text-sm">Contract<select className={field + " w-full"} value={f.contract_type} onChange={(e) => set("contract_type", e.target.value)}><option value="permanent">permanent</option><option value="fixed_term">fixed term</option></select></label>
      <label className="text-sm">Start date<input required type="date" className={field + " w-full"} value={f.start_date} onChange={(e) => set("start_date", e.target.value)} /></label>
      <label className="text-sm">Target bonus<input className={field + " w-full"} value={f.bonus_target} onChange={(e) => set("bonus_target", e.target.value)} /></label>
      <label className="text-sm">Benefits cost<input className={field + " w-full"} value={f.benefits_cost} onChange={(e) => set("benefits_cost", e.target.value)} /></label>
      <button disabled={busy} className={btn + " h-10"}>Raise offer</button>
    </form>
  );
}

function VacancyDetail({ v, canEdit, canOffer, reload }: { v: Vacancy; canEdit: boolean; canOffer: boolean; reload: () => void }) {
  const { error, busy, run } = useAction(reload);
  const [range, setRange] = useState({ min: v.proposed_salary_min ?? "", max: v.proposed_salary_max ?? "" });
  const rangeError = checkSalaryRange(range.min, range.max);
  return (
    <div className="mt-4 bg-white border border-line rounded-lg p-4">
      <h2 className="text-lg font-semibold">{v.vacancy_ref} · {v.position_id}</h2>
      <p className="text-sm text-ink-2">{v.fte} FTE · {v.status}{v.initiated_on ? ` · recruitment initiated ${v.initiated_on}` : " · recruitment not yet initiated"}</p>
      {v.proposed_salary_min !== undefined && (
        <p className="mt-1 text-sm">Proposed salary range: {v.proposed_salary_min ? `${v.proposed_salary_min} – ${v.proposed_salary_max} ${v.currency_code ?? ""}` : "not set"}
          {v.outside_position_range && <span className="text-danger"> ▲ outside the position's approved range</span>}</p>)}
      {v.proposed_salary_min !== undefined && canEdit && v.status === "open" && (
        <form className="mt-2 flex flex-wrap gap-2 items-end" aria-label="Proposed salary range"
          onSubmit={(e) => { e.preventDefault(); if (rangeError) return; run(() => setVacancySalaryRange(v.vacancy_ref, range.min.trim() || null, range.max.trim() || null)); }}>
          <label className="text-sm">Min<input className={field} inputMode="decimal" aria-invalid={!!rangeError} aria-describedby={rangeError ? "range-error" : undefined} value={range.min} onChange={(e) => setRange({ ...range, min: e.target.value })} /></label>
          <label className="text-sm">Max<input className={field} inputMode="decimal" aria-invalid={!!rangeError} aria-describedby={rangeError ? "range-error" : undefined} value={range.max} onChange={(e) => setRange({ ...range, max: e.target.value })} /></label>
          <button className={btn + " h-10"} disabled={busy || !!rangeError}>{range.min.trim() || range.max.trim() ? "Save range" : "Clear range"}</button>
          {rangeError && <p id="range-error" role="status" className="w-full text-sm text-danger">{rangeError}</p>}</form>)}
      {error && <p role="alert" className="mt-2 text-danger">{error}</p>}
      {canEdit && v.status === "open" && (
        <div className="mt-2 flex flex-wrap gap-2">
          <button className={btn} disabled={busy} onClick={() => { const r = askReason("Reason for cancelling this vacancy?"); if (r) run(() => cancelVacancy(v.vacancy_ref, r)); }}>Cancel vacancy</button>
        </div>)}
      {(v.candidates ?? []).filter((c) => c.offer_ref).length > 0 && (
        <div className="mt-3 overflow-x-auto border border-line rounded-lg">
          <table className="w-full text-sm">
            <caption className="sr-only">Offers on {v.vacancy_ref}</caption>
            <thead className="bg-surface-muted text-left text-ink-2"><tr>{["Person", "Offer", "Status", "Actions"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
            <tbody>
              {(v.candidates ?? []).filter((c) => c.offer_ref).map((c) => { const offerRef = c.offer_ref!; return (
                <tr key={c.candidate_ref} className="border-t border-line align-top">
                  <th scope="row" className="px-3 py-2 text-left font-medium">{c.name}</th>
                  <td className="px-3 py-2">{offerRef}</td><td className="px-3 py-2">{label(c.stage)}</td>
                  <td className="px-3 py-2">
                    {canOffer && c.stage === "offer_issued" && <div className="flex flex-wrap gap-1">
                      <button className={btn} disabled={busy} aria-label={`Mark ${c.name} offer accepted`} onClick={() => { const r = askReason("Evidence reference for the acceptance (e.g. signed letter ref)?"); if (r) run(() => acceptOffer(offerRef, r)); }}>Mark accepted</button>
                      <button className={btn} disabled={busy} aria-label={`Mark ${c.name} offer declined`} onClick={() => { const r = askReason("Reason offer was declined?"); if (r) run(() => declineOffer(offerRef, r)); }}>Mark declined</button></div>}
                  </td>
                </tr>); })}
            </tbody>
          </table>
        </div>)}
      {canOffer && v.status === "open" && <>
        <h3 className="mt-4 font-medium">Raise an offer</h3>
        <p className="text-xs text-ink-2">There is no applicant tracking: enter the person's name when you raise the offer. It then needs its own approval (Offer approval) before it can be issued; approving the position does not authorise it.</p>
        <OfferForm busy={busy} onDone={(name, b) => run(async () => { await raiseVacancyOffer(v.vacancy_ref, name, b); })} /></>}

    </div>
  );
}

export function RecruitmentPage() {
  const { me } = useAuth();
  const can = (p: string) => !!me?.permissions.includes(p);
  const [list, setList] = useState<Vacancy[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<Vacancy | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [form, setForm] = useState({ position_id: "", fte: "1.0", target_start_date: "", proposed_salary_min: "", proposed_salary_max: "" });
  const reload = () => setTick((n) => n + 1);
  // Approved positions with room left: pick one instead of typing its ID (the approved role flows straight in).
  const [open, setOpen] = useState<PositionRow[]>([]);
  useEffect(() => {
    if (!can("position:view")) return;
    fetchPositions(new Date().toISOString().slice(0, 10), "approved")
      .then((r) => setOpen(r.filter((x) => Number(x.vacant_fte) > 0))).catch(() => setOpen([]));
  }, [tick]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    let ignore = false;
    fetchVacancies().then((r) => { if (!ignore) { setList(r); setLoadError(null); } })
      .catch(() => { if (!ignore) { setList([]); setLoadError("Could not load vacancies."); } });
    return () => { ignore = true; };
  }, [tick]);

  useEffect(() => {
    if (!selected) { setDetail(null); return; }
    const ctl = new AbortController();
    fetchVacancy(selected, ctl.signal).then((r) => { if (!ctl.signal.aborted) setDetail(r); })
      .catch(() => { if (!ctl.signal.aborted) { setDetail(null); setLoadError("Could not load that vacancy."); } });
    return () => ctl.abort();
  }, [selected, tick]);
  const { error, busy, run } = useAction(reload);

  return (
    <section>
      <h2 className="text-xl font-semibold">Recruitment</h2>
      <p className="mt-1 text-sm text-ink-2">Vacancies are raised only against approved positions and only up to the position's vacant FTE.</p>
      {can("recruitment:edit") && (
        <form aria-label="Open a vacancy" className="mt-4 flex flex-wrap gap-3 items-end bg-white border border-line rounded-lg p-4"
          onSubmit={(e) => { e.preventDefault(); run(async () => { const v = await openVacancy({ ...form, target_start_date: form.target_start_date || undefined, proposed_salary_min: form.proposed_salary_min || undefined, proposed_salary_max: form.proposed_salary_max || undefined }); setSelected(v.vacancy_ref); }); }}>
          {open.length > 0
            ? <label className="text-sm">Approved position
                <select required className={field} value={form.position_id} onChange={(e) => { const p = open.find((x) => x.position_id === e.target.value); setForm({ ...form, position_id: e.target.value, fte: p ? p.vacant_fte : form.fte }); }}>
                  <option value="">Choose a position…</option>
                  {open.map((x) => <option key={x.position_id} value={x.position_id}>{x.position_id} · {x.job_title} ({x.vacant_fte} FTE vacant)</option>)}</select></label>
            : <label className="text-sm">Position ID<input required className={field} value={form.position_id} onChange={(e) => setForm({ ...form, position_id: e.target.value })} /></label>}
          <label className="text-sm">FTE<input required className={field} value={form.fte} onChange={(e) => setForm({ ...form, fte: e.target.value })} /></label>
          <label className="text-sm">Target start<input type="date" className={field} value={form.target_start_date} onChange={(e) => setForm({ ...form, target_start_date: e.target.value })} /></label>
          {can("compensation:view") && <>
            <label className="text-sm">Proposed salary min<input className={field} value={form.proposed_salary_min} onChange={(e) => setForm({ ...form, proposed_salary_min: e.target.value })} /></label>
            <label className="text-sm">Proposed salary max<input className={field} value={form.proposed_salary_max} onChange={(e) => setForm({ ...form, proposed_salary_max: e.target.value })} /></label></>}
          <button className={btn + " h-10"} disabled={busy}>Open vacancy</button>
        </form>)}
      {(error || loadError) && <p role="alert" className="mt-3 text-danger">{error ?? loadError}</p>}
      <div className="mt-4 overflow-x-auto bg-white border border-line rounded-lg">
        <table className="w-full text-sm">
          <caption className="sr-only">Vacancies</caption>
          <thead className="bg-surface-muted text-left text-ink-2"><tr>{["Vacancy", "Position", "Business unit", "FTE", "Status", "Target start"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
          <tbody>
            {list === null && <tr><td colSpan={6} className="px-3 py-6 text-center text-ink-2">Loading…</td></tr>}
            {list?.length === 0 && <tr><td colSpan={6} className="px-3 py-6 text-center text-ink-2">No vacancies.</td></tr>}
            {list?.map((v) => (
              <tr key={v.vacancy_ref} aria-current={selected === v.vacancy_ref} className={`border-t border-line ${selected === v.vacancy_ref ? "bg-brand-subtle" : ""}`}>
                <th scope="row" className="px-3 py-2 text-left"><button className="text-brand underline" onClick={() => setSelected(v.vacancy_ref)}>{v.vacancy_ref}</button></th>
                <td className="px-3 py-2">{v.position_id}</td><td className="px-3 py-2">{v.business_unit ?? "—"}</td><td className="px-3 py-2">{v.fte}</td><td className="px-3 py-2">{v.status}</td><td className="px-3 py-2">{v.target_start_date ?? "—"}</td>
              </tr>))}
          </tbody>
        </table>
      </div>
      {detail && selected === detail.vacancy_ref && <VacancyDetail key={detail.vacancy_ref} v={detail} canEdit={can("recruitment:edit")} canOffer={can("offer:edit")} reload={reload} />}
    </section>
  );
}
