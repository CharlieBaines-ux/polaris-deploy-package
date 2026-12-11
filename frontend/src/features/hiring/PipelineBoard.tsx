import { useEffect, useState } from "react";
import { fetchPipeline, openVacancy, type PipelineRow } from "../../api/client";
import { useAuth } from "../auth/AuthContext";
import { useAction } from "../recruitment/useAction";

/** Where each stage of the board is worked on in the Hiring tab. */
export const STAGE_TAB: Record<string, "role" | "recruit" | "offer" | "starter" | undefined> = {
  role_approval: "role", ready: "recruit", vacancy: "recruit", offer_draft: "offer",
  offer_approval: "offer", offer_authorised: "offer", offer_issued: "recruit", starter: "starter",
};
const ORDER = ["proposed", "role_approval", "ready", "vacancy", "offer_draft", "offer_approval", "offer_authorised",
  "offer_issued", "starter", "filled", "frozen", "closed"];
const btn = "rounded border border-line bg-white px-2 py-1 text-sm hover:bg-surface-muted disabled:opacity-50";

export function PipelineBoard({ onGo }: { onGo: (tab: NonNullable<(typeof STAGE_TAB)[string]>) => void }) {
  const { me } = useAuth();
  const canRecruit = !!me?.permissions.includes("recruitment:edit");
  const [rows, setRows] = useState<PipelineRow[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let off = false;
    fetchPipeline().then((r) => { if (!off) { setRows(r); setLoadError(null); } })
      .catch(() => { if (!off) { setRows([]); setLoadError("Could not load positions."); } });
    return () => { off = true; };
  }, [tick]);
  const { error, busy, run } = useAction(() => setTick((n) => n + 1));

  const counts = new Map<string, { label: string; n: number }>();
  rows?.forEach((r) => counts.set(r.stage, { label: r.stage_label, n: (counts.get(r.stage)?.n ?? 0) + 1 }));
  const stages = ORDER.filter((s) => counts.has(s));
  const shown = (rows ?? []).filter((r) => !filter || r.stage === filter);

  const action = (r: PipelineRow) => {
    if (canRecruit && r.stage === "ready")
      return <button className={btn} disabled={busy} aria-label={`Open a vacancy for ${r.position_id}`}
        onClick={() => run(() => openVacancy({ position_id: r.position_id, fte: r.vacant_fte }))}>Open vacancy</button>;
    const tab = STAGE_TAB[r.stage];
    return tab ? <button className={btn} onClick={() => onGo(tab)} aria-label={`${r.next_action} for ${r.position_id}`}>{r.next_action} →</button>
      : <span className="text-ink-2">{r.next_action || "—"}</span>;
  };

  return (
    <section>
      <h2 className="text-xl font-semibold">All positions</h2>
      <p className="mt-1 text-sm text-ink-2">Every position you are allowed to see, with where it stands. Approving a new role opens its vacancy automatically; an accepted offer becomes a starter automatically.</p>
      <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="Filter by stage">
        <button type="button" aria-pressed={!filter} onClick={() => setFilter("")} className={`${btn} ${!filter ? "border-brand bg-brand-subtle" : ""}`}>All ({rows?.length ?? 0})</button>
        {stages.map((s) => (
          <button key={s} type="button" aria-pressed={filter === s} onClick={() => setFilter(filter === s ? "" : s)}
            className={`${btn} ${filter === s ? "border-brand bg-brand-subtle" : ""}`}>{counts.get(s)!.label} ({counts.get(s)!.n})</button>))}
      </div>
      {(error || loadError) && <p role="alert" className="mt-3 text-danger">{error ?? loadError}</p>}
      <div className="mt-3 overflow-x-auto bg-white border border-line rounded-lg">
        <table className="w-full text-sm">
          <caption className="sr-only">Positions and their hiring stage</caption>
          <thead className="bg-surface-muted text-left text-ink-2"><tr>
            {["Position", "BU / Division / Dept", "Approved FTE", "Vacant FTE", "Stage", "Detail", "Next step"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
          <tbody>
            {rows === null && <tr><td colSpan={7} className="px-3 py-6 text-center text-ink-2">Loading…</td></tr>}
            {rows !== null && shown.length === 0 && <tr><td colSpan={7} className="px-3 py-6 text-center text-ink-2">No positions.</td></tr>}
            {shown.map((r) => (
              <tr key={r.position_id} className="border-t border-line align-top">
                <th scope="row" className="px-3 py-2 text-left font-medium">{r.position_id}<div className="text-xs font-normal text-ink-2">{r.job_title} · {r.grade}</div></th>
                <td className="px-3 py-2">{r.business_unit} / {r.division} / {r.department}</td>
                <td className="px-3 py-2">{r.approved_fte}</td><td className="px-3 py-2">{r.vacant_fte}</td>
                <td className="px-3 py-2">{r.stage_label}</td>
                <td className="px-3 py-2 text-ink-2">{[r.vacancy_ref, r.offer_ref && `${r.offer_ref} · ${r.candidate_name}`, r.starter_ref].filter(Boolean).join(" · ") || "—"}</td>
                <td className="px-3 py-2">{action(r)}</td>
              </tr>))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
