import { useCallback, useEffect, useState } from "react";
import {
  ApiError, decideApproval, fetchApproval, fetchApprovalRequests, fetchInbox, type ApprovalDetail, type ApprovalSummary,
} from "../../api/client";

const TYPE: Record<string, string> = { headcount: "Headcount", external_engagement: "External engagement", offer: "Offer", movement: "Employee change", budget: "Budget", position_status: "Position status" };

export function ApprovalsPage({ offersOnly = false }: { offersOnly?: boolean }) {
  const [inbox, setInbox] = useState<ApprovalSummary[]>([]);
  const [all, setAll] = useState<ApprovalSummary[]>([]);
  const [open, setOpen] = useState<ApprovalDetail | null>(null);
  const [comment, setComment] = useState("");
  const [error, setError] = useState<string | null>(null);
  const keep = (r: ApprovalSummary) => !offersOnly || r.request_type === "offer";
  const keepOther = (r: ApprovalSummary) => offersOnly || r.request_type !== "offer";

  const load = useCallback(() => {
    fetchInbox().then(setInbox).catch(() => setInbox([]));
    fetchApprovalRequests().then(setAll).catch(() => setError("Could not load approvals."));
  }, []);
  useEffect(load, [load]);

  async function act(decision: "approve" | "reject" | "return") {
    if (!open) return;
    setError(null);
    try { setOpen(await decideApproval(open.id, decision, comment)); setComment(""); load(); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Action failed."); }
  }
  const canAct = open && open.status === "pending" && inbox.some((i) => i.id === open.id);

  const table = (rows: ApprovalSummary[], title: string) => (
    <div className="mt-4 bg-white border border-line rounded-lg overflow-x-auto">
      <h2 className="px-3 pt-3 font-medium">{title} ({rows.length})</h2>
      <table className="w-full text-sm mt-2">
        <caption className="sr-only">{title}</caption>
        <thead className="bg-surface-muted text-left text-ink-2"><tr>
          {["Request", "Type", "Business unit", "Status", "Waiting on", "Requester", ""].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
        <tbody>
          {rows.length === 0 && <tr><td colSpan={7} className="px-3 py-4 text-center text-ink-2">Nothing here.</td></tr>}
          {rows.map((r) => (
            <tr key={r.id} className="border-t border-line">
              <td className="px-3 py-2 font-medium">{r.title}</td><td className="px-3 py-2">{TYPE[r.request_type]}</td><td className="px-3 py-2">{r.business_unit ?? "—"}</td>
              <td className="px-3 py-2 capitalize">{r.status}</td><td className="px-3 py-2">{r.current_step?.name ?? "—"}</td>
              <td className="px-3 py-2">{r.requester}</td>
              <td className="px-3 py-2"><button className="text-brand underline" onClick={() => fetchApproval(r.id).then(setOpen)}>Open</button></td>
            </tr>))}
        </tbody>
      </table>
    </div>);

  return (
    <section>
      <h2 className="text-xl font-semibold">{offersOnly ? "Offer approvals" : "Role and change approvals"}</h2>
      {error && <p role="alert" className="mt-3 text-danger">{error}</p>}
      {table(inbox.filter(keep).filter(offersOnly ? () => true : keepOther), "Awaiting your decision")}
      {table(all.filter(keep).filter(offersOnly ? () => true : keepOther), "All requests you can see")}

      {open && (
        <div className="mt-4 bg-white border border-line rounded-lg p-4" aria-live="polite">
          <div className="flex justify-between"><h2 className="font-medium">{open.title} · round {open.round} · <span className="capitalize">{open.status}</span></h2>
            <button className="text-ink-2 underline text-sm" onClick={() => setOpen(null)}>Close</button></div>
          <ol className="mt-3 text-sm space-y-1">
            {open.steps.map((s, i) => (
              <li key={i} className={s.round === open.round ? "" : "text-ink-2"}>
                R{s.round} · {s.name} <span className="text-ink-2">({s.role})</span> — <strong className="capitalize">{s.status}</strong>{s.note ? ` · ${s.note}` : ""}
              </li>))}
          </ol>
          {open.context && <details className="mt-3 text-sm"><summary>Routing details</summary>
            <dl className="mt-1 grid grid-cols-[max-content_1fr] gap-x-4">{Object.entries(open.context).map(([k, v]) => (
              <div key={k} className="contents"><dt className="text-ink-2">{k.replace(/_/g, " ")}</dt><dd>{String(v)}</dd></div>))}</dl></details>}
          <h3 className="mt-3 text-sm font-medium">History</h3>
          <ul className="text-sm">{open.decisions.map((d, i) => (
            <li key={i}>R{d.round} · {d.decision} by {d.actor}{d.on_behalf_of ? ` (for ${d.on_behalf_of})` : ""}{d.comment ? ` — “${d.comment}”` : d.comment_hidden ? " — comment hidden (may contain pay details)" : ""}</li>))}</ul>
          {canAct && (
            <div className="mt-4 flex flex-wrap gap-3 items-end">
              <label className="text-sm flex-1 min-w-48">Comment (required to reject or return)
                <input value={comment} onChange={(e) => setComment(e.target.value)} className="mt-1 block w-full border border-line rounded px-3 py-2" /></label>
              <button onClick={() => act("approve")} className="bg-brand hover:bg-brand-hover text-white rounded px-4 py-2">Approve</button>
              <button onClick={() => act("return")} className="border border-brand text-brand rounded px-4 py-2">Return for edit</button>
              <button onClick={() => act("reject")} className="border border-danger text-danger rounded px-4 py-2">Reject</button>
            </div>)}
        </div>)}
    </section>
  );
}
