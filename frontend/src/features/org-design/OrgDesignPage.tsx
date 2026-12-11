import { useEffect, useMemo, useState } from "react";
import { ApiError, fetchCostCurrencies } from "../../api/client";
import { useAuth } from "../auth/AuthContext";
import { fetchStructure, type OrgNode, type Structure } from "./api";
import { nodeKey } from "./model";
import { Proposals } from "./Proposals";
import { ReportingLines } from "./ReportingLines";
import { StructureNotes, StructureTable } from "./StructureTable";

const pad = (n: number) => String(n).padStart(2, "0");
const today = () => { const d = new Date(); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; };
const input = "mt-1 block border border-line rounded px-2 py-1.5 bg-white";

export function OrgDesignPage() {
  const { me } = useAuth();
  const can = (perm: string) => !!me?.permissions.includes(perm);
  const seesPay = can("compensation:view");
  const [tab, setTab] = useState<"live" | "proposals">("live");
  const [asAt, setAsAt] = useState(today);
  const [currency, setCurrency] = useState("USD");
  const [currencies, setCurrencies] = useState<string[]>(["USD"]);
  const [data, setData] = useState<Structure | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState<OrgNode | null>(null);
  // Proposals cover the whole company; the server says whether this user (role and scope) may open them.
  const [proposalsAllowed, setProposalsAllowed] = useState(false);
  const q = useMemo(() => ({ as_at: asAt, currency }), [asAt, currency]);

  useEffect(() => {
    if (!seesPay) return;
    fetchCostCurrencies().then((c) => { setCurrencies(c.allowed); setCurrency((p) => (c.allowed.includes(p) ? p : c.default)); })
      .catch(() => { /* USD stays available */ });
  }, [seesPay]);

  useEffect(() => {
    if (tab !== "live") return;
    const ctl = new AbortController();
    setLoading(true); setError(null);
    fetchStructure(q, ctl.signal)
      .then((d) => { if (!ctl.signal.aborted) { setData(d); setProposalsAllowed(!!d.proposals_available); setLoading(false); } })
      .catch((e: unknown) => {
        if (ctl.signal.aborted) return;
        setData(null); setLoading(false);
        setError(e instanceof ApiError ? e.message : "Could not load the structure.");
      });
    return () => ctl.abort();
  }, [q, tab]);

  return (
    <section>
      <h2 className="text-xl font-semibold">Organisation design</h2>
      <p className="mt-1 text-sm text-ink-2">Group → business unit → division → department, with people, positions, vacancies and owners. Proposed structures are kept apart from the live one{seesPay ? "" : "; cost appears only for roles that may see pay"}.</p>
      <form className="mt-3 bg-white border border-line rounded-lg p-4 flex flex-wrap gap-4 items-end" aria-label="Organisation options" onSubmit={(e) => e.preventDefault()}>
        <label className="text-sm">As at<input type="date" className={input} value={asAt} onChange={(e) => { if (e.target.value) { setAsAt(e.target.value); setSelected(null); } }} /></label>
        {seesPay && <label className="text-sm">Reporting currency
          <select className={input} value={currency} onChange={(e) => setCurrency(e.target.value)}>{currencies.map((c) => <option key={c}>{c}</option>)}</select></label>}
      </form>
      {proposalsAllowed && (
        <div className="mt-4 flex gap-2" role="tablist" aria-label="Organisation design view">
          {(["live", "proposals"] as const).map((t) => (
            <button key={t} id={`od-tab-${t}`} type="button" role="tab" aria-selected={tab === t} aria-controls="od-panel" onClick={() => setTab(t)}
              className={`rounded px-3 py-1.5 text-sm border ${tab === t ? "bg-brand text-white border-brand" : "bg-white border-line"}`}>
              {t === "live" ? "Live structure" : "Proposed structures"}
            </button>
          ))}
        </div>
      )}
      <div id="od-panel" role={proposalsAllowed ? "tabpanel" : undefined} aria-labelledby={proposalsAllowed ? `od-tab-${tab}` : undefined}>
      {tab === "live" && <>
        {error && <p role="alert" className="mt-4 text-danger">{error}</p>}
        {loading && <p role="status" className="mt-4 text-ink-2">{data ? "Updating…" : "Loading…"}</p>}
        {data && <div aria-busy={loading} className={loading ? "opacity-50" : ""}>
          <StructureTable data={data} onSelect={setSelected} selected={selected ? nodeKey(selected) : null} />
          <StructureNotes data={data} />
          <p className="mt-1 text-sm text-ink-2">Select a unit name to see its reporting lines.</p>
        </div>}
        {selected && <ReportingLines node={selected} asAt={asAt} onClose={() => setSelected(null)} />}
      </>}
      {tab === "proposals" && proposalsAllowed && <Proposals canEdit={can("org_design:edit")} q={q} />}
      </div>
    </section>
  );
}
