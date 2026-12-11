import { useState } from "react";
import { useAuth } from "../auth/AuthContext";
import { ReconciliationPage } from "../reconciliation/ReconciliationPage";
import { ReportingPage } from "../reporting/ReportingPage";
import { AdministrationPage } from "./AdministrationPage";

const ADMIN = ["import", "audit:view", "approval:config", "org:edit"];
const REPORT = ["employee:view", "position:view", "recruitment:view", "offer:view", "external:view", "budget:view", "compensation:view"];

/** Administration, data reconciliation and reporting in one tab; each section shows only to a login that may use it. */
export function AdminHubPage() {
  const { me } = useAuth();
  const has = (perms: string[]) => perms.some((p) => me?.permissions.includes(p));
  const views = [
    ...(has(ADMIN) ? [{ id: "admin" as const, label: "Administration" }] : []),
    ...(has(["reconcile:view"]) ? [{ id: "recon" as const, label: "Data reconciliation" }] : []),
    ...(has(REPORT) ? [{ id: "report" as const, label: "Reporting" }] : []),
  ];
  const [view, setView] = useState<"admin" | "recon" | "report">(views[0]?.id ?? "admin");
  const current = views.find((v) => v.id === view) ?? views[0];
  if (!current) return <p className="p-6 text-ink-2">Nothing to show for your role.</p>;
  return (
    <section>
      <h1 className="text-2xl font-semibold">Administration</h1>
      {views.length > 1 && (
        <div role="tablist" aria-label="Administration sections" className="mt-3 flex gap-2 border-b border-line">
          {views.map((v) => (
            <button key={v.id} type="button" role="tab" aria-selected={current.id === v.id} onClick={() => setView(v.id)}
              className={`px-4 py-2 text-sm border-b-2 ${current.id === v.id ? "border-brand font-medium" : "border-transparent text-ink-2"}`}>{v.label}</button>))}
        </div>)}
      <div className="mt-4">
        {current.id === "admin" && <AdministrationPage />}
        {current.id === "recon" && <ReconciliationPage />}
        {current.id === "report" && <ReportingPage />}
      </div>
    </section>
  );
}
