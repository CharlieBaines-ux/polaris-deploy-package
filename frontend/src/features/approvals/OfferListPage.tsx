import { useEffect, useState } from "react";
import { fetchOffers, type OfferRow } from "../../api/client";
import { ApprovalsPage } from "./ApprovalsPage";

export function OfferApprovalsPage() {
  const [offers, setOffers] = useState<OfferRow[] | null>(null);
  useEffect(() => { fetchOffers().then(setOffers).catch(() => setOffers([])); }, []);
  return (
    <>
      <ApprovalsPage offersOnly />
      <section className="mt-8">
        <h2 className="text-lg font-semibold">Offers</h2>
        <div className="mt-2 overflow-x-auto bg-white border border-line rounded-lg">
          <table className="w-full text-sm">
            <caption className="sr-only">Offer requests</caption>
            <thead className="bg-surface-muted text-left text-ink-2"><tr>
              {["Offer", "Position", "Business unit", "Candidate", "Status", "Version", "Salary", "Annual loaded cost", "Variance vs approved", "Flags"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
            <tbody>
              {offers && offers.length === 0 && <tr><td colSpan={10} className="px-3 py-4 text-center text-ink-2">No offers.</td></tr>}
              {offers?.map((o) => {
                const c = o.terms.computed;
                const flags = [c.salary_above_range && "Above range", c.salary_above_vacancy_range && "Above vacancy range", c.over_total_cost && "Over approved cost", c.non_standard_pay && "Non-standard pay"].filter(Boolean);
                return (
                  <tr key={o.offer_ref} className="border-t border-line">
                    <td className="px-3 py-2 font-medium">{o.offer_ref}</td><td className="px-3 py-2">{o.position_id}</td><td className="px-3 py-2">{o.business_unit ?? "—"}</td>
                    <td className="px-3 py-2">{o.candidate_name}</td><td className="px-3 py-2 capitalize">{o.status.replace("_", " ")}</td>
                    <td className="px-3 py-2">v{o.current_version}{o.approved_version ? ` (approved v${o.approved_version})` : ""}</td>
                    <td className="px-3 py-2">{o.terms.final_salary ? `${o.terms.final_salary} final (proposed ${o.terms.proposed_salary})` : `${o.terms.proposed_salary} proposed`} {o.terms.currency_code}</td>
                    <td className="px-3 py-2">{c.annual_fully_loaded_cost}</td><td className="px-3 py-2">{c.variance_vs_approved ?? "—"}</td>
                    <td className="px-3 py-2">{flags.length ? flags.map((f) => `▲ ${f}`).join(", ") : "—"}</td>
                  </tr>);
              })}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}
