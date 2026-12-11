import { useEffect, useRef, useState } from "react";
import { fetchCostCurrencies, fetchRef, type RefItem } from "../../api/client";
import type { ScorecardUnit } from "../scorecards/api";

export interface FilterState {
  as_at: string; period_from: string; business_unit: string; division: string; department: string;
  legal_entity: string; country: string; cost_centre: string; slt: string; exco: string; currency: string;
}
const ORG: [keyof FilterState, string, string][] = [
  ["business_unit", "Business unit", "business-units"], ["division", "Division", "divisions"],
  ["department", "Department", "departments"], ["legal_entity", "Entity", "legal-entities"],
  ["country", "Country", "countries"], ["cost_centre", "Cost centre", "cost-centres"],
];
const input = "mt-1 block w-full border border-line rounded px-3 py-2 bg-white text-sm";

/** A login limited to some business units or divisions may pick only those: no "All", no one else's units. */
export function DashboardFilters({ value, onChange, units }: { value: FilterState; onChange: (v: FilterState) => void; units?: ScorecardUnit[] }) {
  const [refs, setRefs] = useState<Record<string, RefItem[]>>({});
  const [currencies, setCurrencies] = useState<string[]>(["USD"]);
  const [loadError, setLoadError] = useState(false);
  const [draft, setDraft] = useState({ slt: value.slt, exco: value.exco });
  const latest = useRef(value);
  latest.current = value;

  // SLT/ExCo are free text: commit after a pause so typing does not fire a request per keystroke.
  useEffect(() => {
    if (draft.slt === latest.current.slt && draft.exco === latest.current.exco) return;
    const t = setTimeout(() => onChange({ ...latest.current, ...draft }), 400);
    return () => clearTimeout(t);
  }, [draft]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    ORG.forEach(([, , slug]) => fetchRef(slug).then((r) => setRefs((p) => ({ ...p, [slug]: r }))).catch(() => setLoadError(true)));
    fetchCostCurrencies().then((c) => setCurrencies(c.allowed)).catch(() => setLoadError(true));
  }, []);

  const set = (patch: Partial<FilterState>) => onChange({ ...value, ...patch });
  // Narrow child lists by the chosen parent so an impossible combination cannot be picked.
  const options = (key: keyof FilterState, slug: string) => {
    const all = (refs[slug] ?? []).filter((r) => r.is_active || r.code === value[key]);
    if (units && key === "business_unit") return all.filter((r) => units.some((u) => u.code === r.code));
    if (units && key === "division") {
      const u = units.find((x) => x.code === value.business_unit);
      if (!u) return [];
      return all.filter((r) => r.parent_code === u.code && (u.whole_unit || u.divisions.some((d) => d.code === r.code)));
    }
    if (key === "division" && value.business_unit) return all.filter((r) => r.parent_code === value.business_unit);
    if (key === "department" && value.division) return all.filter((r) => r.parent_code === value.division);
    return all;
  };
  // Without "All": the whole business unit is a choice only when the login holds the whole unit.
  const hasAll = (key: keyof FilterState) => !units || !(key === "business_unit" || (key === "division" && !units.find((u) => u.code === value.business_unit)?.whole_unit));
  const pick = (key: keyof FilterState, v: string) => {
    const reset: Partial<FilterState> = key === "business_unit" ? { division: "", department: "" } : key === "division" ? { department: "" } : {};
    set({ [key]: v, ...reset } as Partial<FilterState>);
  };

  return (
    <form aria-label="Dashboard filters" className="mt-4 grid gap-3 grid-cols-2 md:grid-cols-4 xl:grid-cols-6 bg-white border border-line rounded-lg p-4"
      onSubmit={(e) => e.preventDefault()}>
      <label className="text-sm">As at
        <input type="date" className={input} value={value.as_at} onChange={(e) => e.target.value && set({ as_at: e.target.value, period_from: value.period_from > e.target.value ? e.target.value : value.period_from })} /></label>
      <label className="text-sm">Period from
        <input type="date" className={input} value={value.period_from} max={value.as_at} onChange={(e) => e.target.value && set({ period_from: e.target.value })} /></label>
      {ORG.map(([key, label, slug]) => (
        <label key={key} className="text-sm">{label}
          <select className={input} value={value[key]} onChange={(e) => pick(key, e.target.value)}>
            {hasAll(key) && <option value="">All</option>}
            {options(key, slug).map((r) => <option key={r.code} value={r.code}>{r.name === r.code ? r.code : `${r.code} · ${r.name}`}</option>)}
          </select></label>))}
      <label className="text-sm">SLT member (ID)
        <input className={input} value={draft.slt} placeholder="Employee ID" onChange={(e) => setDraft({ ...draft, slt: e.target.value.trim() })} /></label>
      <label className="text-sm">ExCo member (ID)
        <input className={input} value={draft.exco} placeholder="Employee ID" onChange={(e) => setDraft({ ...draft, exco: e.target.value.trim() })} /></label>
      <label className="text-sm">Reporting currency
        <select className={input} value={value.currency} onChange={(e) => set({ currency: e.target.value })}>
          {currencies.map((c) => <option key={c}>{c}</option>)}</select></label>
      {loadError && <p role="status" className="col-span-full text-sm text-warning">Some filter lists could not be loaded; choices may be incomplete.</p>}
    </form>
  );
}
