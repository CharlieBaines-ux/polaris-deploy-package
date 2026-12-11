import { useEffect, useState } from "react";
import { ApiError, fetchCostCurrencies } from "../../api/client";
import { choices, fetchScorecard, fetchUnits, type ScorecardChoice, type Scorecard } from "./api";
import { BudgetBlock, CostBlock, ExternalBlock, PeopleBlock, WorkforceBlock } from "./ScorecardSections";

const pad = (n: number) => String(n).padStart(2, "0");
const today = () => { const d = new Date(); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; };
const input = "mt-1 block border border-line rounded px-2 py-1.5 bg-white";

export function ScorecardPage({ start }: { start?: { business_unit: string; division: string } } = {}) {
  const [options, setOptions] = useState<ScorecardChoice[] | null>(null);
  const [currencies, setCurrencies] = useState<string[]>(["USD"]);
  const [q, setQ] = useState(() => ({ business_unit: "", division: "", as_at: today(), period_from: `${today().slice(0, 4)}-01-01`, currency: "USD" }));
  const [data, setData] = useState<Scorecard | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    fetchUnits().then((u) => { const o = choices(u); setOptions(o); setQ((p) => { if (p.business_unit || !o.length) return p; const m = o.find((x) => start && x.business_unit === start.business_unit && x.division === start.division) ?? o[0]; return { ...p, business_unit: m.business_unit, division: m.division }; }); })
      .catch((e: unknown) => setError(e instanceof ApiError ? e.message : "Could not load scorecards."));
    fetchCostCurrencies().then((c) => {
      setCurrencies(c.allowed);
      setQ((p) => (c.allowed.includes(p.currency) ? p : { ...p, currency: c.default }));
    }).catch(() => { /* USD stays available */ });
  }, [start?.business_unit, start?.division]); // eslint-disable-line react-hooks/exhaustive-deps -- the unit is picked once, on first load

  useEffect(() => {
    if (!q.business_unit) return;
    const ctl = new AbortController();
    setLoading(true); setError(null);
    fetchScorecard(q, ctl.signal)
      .then((r) => { if (!ctl.signal.aborted) { setData(r); setLoading(false); } })
      .catch((e: unknown) => {
        if (ctl.signal.aborted) return;
        setData(null); setLoading(false);
        setError(e instanceof ApiError ? e.message : "Could not load the scorecard.");
      });
    return () => ctl.abort();
  }, [q]);

  // A different unit must never show the previous unit's figures, even briefly.
  const set = (patch: Partial<typeof q>) => {
    if ((patch.business_unit !== undefined && patch.business_unit !== q.business_unit) || (patch.division !== undefined && patch.division !== q.division)) setData(null);
    setQ((p) => ({ ...p, ...patch }));
  };
  return (
    <section>
      <h2 className="text-xl font-semibold">Scorecard</h2>
      <p className="mt-1 text-sm text-ink-2">One business unit or one division at a time. An SLT member manages a division; ExCo manage a business unit. Amounts appear only for roles that may see pay and budgets.</p>
      <form className="mt-3 bg-white border border-line rounded-lg p-4 flex flex-wrap gap-4 items-end" aria-label="Scorecard options" onSubmit={(e) => e.preventDefault()}>
        <label className="text-sm">Business unit or division
          <select className={input} value={q.division ? `${q.business_unit}|${q.division}` : q.business_unit} disabled={!options?.length}
            onChange={(e) => { const o = options?.find((x) => x.value === e.target.value); if (o) set({ business_unit: o.business_unit, division: o.division }); }}>
            {(options ?? []).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select></label>
        <label className="text-sm">As at<input type="date" className={input} value={q.as_at} onChange={(e) => e.target.value && set({ as_at: e.target.value })} /></label>
        <label className="text-sm">Period from<input type="date" className={input} value={q.period_from} onChange={(e) => e.target.value && set({ period_from: e.target.value })} /></label>
        <label className="text-sm">Reporting currency
          <select className={input} value={q.currency} onChange={(e) => set({ currency: e.target.value })}>{currencies.map((c) => <option key={c}>{c}</option>)}</select></label>
      </form>
      {options?.length === 0 && <p className="mt-4 text-ink-2">No business units or divisions are assigned to you.</p>}
      {error && <p role="alert" className="mt-4 text-danger">{error}</p>}
      {loading && <p role="status" className="mt-4 text-ink-2">{data ? "Updating…" : "Loading…"}</p>}
      {data && <div aria-busy={loading} className={loading ? "opacity-50" : ""}>
        <h2 className="mt-5 text-xl font-semibold">{data.business_unit.code} · {data.business_unit.name}{data.division ? ` · ${data.division.code} ${data.division.name}` : ""}</h2>
        <WorkforceBlock s={data} /><PeopleBlock s={data} /><CostBlock s={data} /><BudgetBlock s={data} /><ExternalBlock s={data} />
      </div>}
    </section>
  );
}
