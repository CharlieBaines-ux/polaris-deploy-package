import { useEffect, useState } from "react";
import { fetchInbox, fetchPipeline, fetchMovements, fetchOffers, fetchStarters, fetchVacancies } from "../../api/client";
import { ApprovalsPage } from "../approvals/ApprovalsPage";
import { OfferApprovalsPage } from "../approvals/OfferListPage";
import { useAuth } from "../auth/AuthContext";
import { MovementsPage } from "../movements/MovementsPage";
import { RecruitmentPage } from "../recruitment/RecruitmentPage";
import { StartersPage } from "../recruitment/StartersPage";
import { PipelineBoard } from "./PipelineBoard";

type Stage = "all" | "role" | "recruit" | "offer" | "starter" | "leaver";
interface Def { id: Stage; title: string; hint: string; perms: string[]; pipeline: boolean }

/** The hiring flow in order: an approved role is opened as a vacancy, a preferred candidate gets an offer, the
 * approved offer becomes a starter on acceptance. Leavers and movements sit beside the flow, not in it. */
const STAGES: Def[] = [
  { id: "all", title: "All positions", hint: "Every position you can see and the next step for each", perms: ["recruitment:view"], pipeline: false },
  { id: "role", title: "Role approval", hint: "Headcount and change requests waiting for a decision", perms: ["approval:request", "approval:act"], pipeline: true },
  { id: "recruit", title: "Recruitment", hint: "Open a vacancy on an approved position, then raise an offer with the person's name", perms: ["recruitment:view"], pipeline: true },
  { id: "offer", title: "Offer approval", hint: "Offers need their own approval before they are issued", perms: ["offer:view"], pipeline: true },
  { id: "starter", title: "Starters", hint: "Accepted offers: assign the Employee ID, then commence", perms: ["recruitment:view"], pipeline: true },
  { id: "leaver", title: "Leavers & movements", hint: "Resignations, transfers and pay or capacity changes", perms: ["employee:view"], pipeline: false },
];

type Counts = Partial<Record<Stage, number>>;

function useCounts(allowed: Set<Stage>, tick: number): Counts {
  const [counts, setCounts] = useState<Counts>({});
  useEffect(() => {
    let off = false;
    const n = (id: Stage, p: () => Promise<number>) => {
      if (allowed.has(id)) p().then((c) => { if (!off) setCounts((prev) => ({ ...prev, [id]: c })); }).catch(() => undefined);
    };
    n("all", () => fetchPipeline().then((r) => r.filter((x) => !["filled", "frozen", "closed"].includes(x.stage)).length));
    n("role", () => fetchInbox().then((r) => r.filter((x) => x.request_type !== "offer").length));
    n("recruit", () => fetchVacancies().then((r) => r.filter((v) => v.status === "open").length));
    n("offer", () => fetchOffers().then((r) => r.filter((o) => ["pending_approval", "authorised", "issued"].includes(o.status)).length));
    n("starter", () => fetchStarters().then((r) => r.filter((s) => s.status === "pending").length));
    n("leaver", () => fetchMovements().then((r) => r.filter((m) => ["draft", "pending_approval"].includes(m.status)).length));
    return () => { off = true; };
  }, [allowed, tick]);
  return counts;
}

export function HiringPage() {
  const { me } = useAuth();
  const stages = STAGES.filter((s) => s.perms.some((p) => me?.permissions.includes(p)));
  const key = stages.map((s) => s.id).join();
  const [allowed, setAllowed] = useState(() => new Set(stages.map((s) => s.id)));
  useEffect(() => setAllowed(new Set(key ? (key.split(",") as Stage[]) : [])), [key]);
  const [active, setActive] = useState<Stage>(stages[0]?.id ?? "role");
  const [tick, setTick] = useState(0);
  const counts = useCounts(allowed, tick);
  const current = stages.find((s) => s.id === active) ?? stages[0];
  if (!current) return <p className="p-6 text-ink-2">Nothing to show for your role.</p>;
  const go = (id: Stage) => { setActive(id); setTick((n) => n + 1); };
  const next = current.pipeline ? stages[stages.indexOf(current) + 1] : undefined;

  return (
    <section>
      <h1 className="text-2xl font-semibold">Hiring and Workforce</h1>
      <p className="mt-1 text-sm text-ink-2">One place for the whole flow, separate from Positions & Headcount: an approved role opens its vacancy automatically, a preferred candidate gets an offer, the approved and accepted offer becomes a starter. The numbers show items waiting for action.</p>
      <nav aria-label="Hiring stages" className="mt-4">
        <ol className="flex flex-wrap gap-2">
          {stages.map((s) => (
            <li key={s.id}>
              <button type="button" aria-current={s.id === current.id ? "step" : undefined} onClick={() => go(s.id)}
                className={`rounded-lg border px-3 py-2 text-sm text-left min-w-40 ${s.id === current.id ? "border-brand bg-brand-subtle font-medium" : "border-line bg-white hover:bg-surface-muted"}`}>
                <span className="block text-xs text-ink-2">{s.id === "all" ? "Overview" : s.pipeline ? `Step ${stages.filter((x) => x.pipeline).indexOf(s) + 1}` : "Alongside"}</span>
                {s.title}
                <span className="ml-2 inline-block rounded-full bg-surface-muted px-2 text-xs" aria-label={`${counts[s.id] ?? 0} waiting`}>{counts[s.id] ?? 0}</span>
              </button>
            </li>))}
        </ol>
        <p className="mt-2 text-sm text-ink-2">{current.hint}.</p>
      </nav>
      <div className="mt-4">
        {current.id === "all" && <PipelineBoard onGo={go} />}
        {current.id === "role" && <ApprovalsPage />}
        {current.id === "recruit" && <RecruitmentPage />}
        {current.id === "offer" && <OfferApprovalsPage />}
        {current.id === "starter" && <StartersPage />}
        {current.id === "leaver" && <MovementsPage />}
      </div>
      {next && <p className="mt-6"><button type="button" className="text-brand underline" onClick={() => go(next.id)}>Next step: {next.title} →</button></p>}
    </section>
  );
}
