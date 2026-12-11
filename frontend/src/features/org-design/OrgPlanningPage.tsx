import { useState } from "react";
import { useAuth } from "../auth/AuthContext";
import { ScenarioPage } from "../scenarios/ScenarioPage";
import { OrgDesignPage } from "./OrgDesignPage";

/** Organisation design and scenario planning share one tab: the live structure and proposals beside what-if models. */
export function OrgPlanningPage() {
  const { me } = useAuth();
  const can = (p: string) => !!me?.permissions.includes(p);
  const views = [
    ...(can("employee:view") ? [{ id: "org" as const, label: "Organisation design" }] : []),
    ...(can("scenario:view") ? [{ id: "scenarios" as const, label: "Scenario planning" }] : []),
  ];
  const [view, setView] = useState<"org" | "scenarios">(views[0]?.id ?? "org");
  const current = views.find((v) => v.id === view) ?? views[0];
  if (!current) return <p className="p-6 text-ink-2">Nothing to show for your role.</p>;
  return (
    <section>
      <h1 className="text-2xl font-semibold">Organisation &amp; Scenarios</h1>
      <p className="mt-1 text-sm text-ink-2">Design the structure and test what-if scenarios in one place. Drafts and scenarios never change live records.</p>
      {views.length > 1 && (
        <div role="tablist" aria-label="Organisation and scenarios" className="mt-3 flex gap-2 border-b border-line">
          {views.map((v) => (
            <button key={v.id} type="button" role="tab" aria-selected={current.id === v.id} onClick={() => setView(v.id)}
              className={`px-4 py-2 text-sm border-b-2 ${current.id === v.id ? "border-brand font-medium" : "border-transparent text-ink-2"}`}>{v.label}</button>))}
        </div>)}
      <div className="mt-4">{current.id === "org" ? <OrgDesignPage /> : <ScenarioPage />}</div>
    </section>
  );
}
