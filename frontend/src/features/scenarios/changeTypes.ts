/** Form definitions for each scenario change type (mirrors the backend schemas). */
export type FieldKind = "text" | "number" | "ids" | "currency";
export interface FieldDef { name: string; label: string; kind: FieldKind; optional?: boolean; hint?: string; each?: boolean }

const HIRE: FieldDef[] = [
  { name: "business_unit", label: "Business unit code", kind: "text" },
  { name: "division", label: "Division code", kind: "text" },
  { name: "department", label: "Department code", kind: "text" },
  { name: "country", label: "Country code", kind: "text" },
  { name: "legal_entity", label: "Legal entity code", kind: "text" },
  { name: "job_title", label: "Job title", kind: "text" },
  { name: "base_salary", label: "Annual FTE salary", kind: "number" },
  { name: "fte", label: "FTE", kind: "number", hint: "0.1–1.5" },
  { name: "currency_code", label: "Salary currency", kind: "currency" },
];
const IDS: FieldDef = { name: "employee_ids", label: "Employee ids", kind: "ids", hint: "comma or line separated" };

export const CHANGE_TYPES: Record<string, { label: string; fields: FieldDef[] }> = {
  add_headcount: { label: "Increase headcount (new hires)", fields: [{ name: "count", label: "Number of people", kind: "number" }, ...HIRE] },
  remove_employees: {
    label: "Reduce headcount (exits)", fields: [IDS,
      { name: "exit_cost", label: "Exit cost per person (one-off)", kind: "number", optional: true, hint: "only if known — no formula is assumed" },
      { name: "exit_cost_currency", label: "Exit cost currency", kind: "currency", optional: true }],
  },
  create_positions: { label: "Create positions", fields: [{ name: "count", label: "Number of positions", kind: "number" }, ...HIRE] },
  remove_position: { label: "Remove a position", fields: [{ name: "position_id", label: "Position id", kind: "text" }] },
  salary_change: { label: "Salary change (%)", fields: [IDS, { name: "pct", label: "Change %", kind: "number", hint: "e.g. 3 or -5" }] },
  fte_change: { label: "FTE change", fields: [{ name: "employee_id", label: "Employees", kind: "ids", each: true, hint: "one change is added per person" }, { name: "fte", label: "New FTE", kind: "number" }] },
  move_org: {
    label: "Move to another department / division", fields: [IDS,
      { name: "business_unit", label: "Business unit code", kind: "text" }, { name: "division", label: "Division code", kind: "text" },
      { name: "department", label: "Department code", kind: "text" }],
  },
  change_allocation: {
    label: "Change country / entity", fields: [IDS,
      { name: "country", label: "Country code", kind: "text" }, { name: "legal_entity", label: "Legal entity code", kind: "text" }],
  },
  reduce_contractor_spend: {
    label: "Reduce contractor spend", fields: [{ name: "engagement_id", label: "Engagement id", kind: "text" },
      { name: "pct", label: "Reduction %", kind: "number", hint: "1–100" }],
  },
  replace_external: {
    label: "Replace external resource with an employee",
    fields: [{ name: "engagement_id", label: "Engagement id", kind: "text" }, ...HIRE],
  },
};

/** Returns the params, or throws an Error naming the first field that is not a valid number. */
export function toParams(fields: FieldDef[], values: Record<string, string>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const f of fields) {
    const v = (values[f.name] ?? "").trim();
    if (!v) continue;
    if (f.kind === "ids") out[f.name] = v.split(/[\s,;]+/).filter(Boolean);
    else if (f.kind === "number") {
      if (!/^-?\d+(\.\d+)?$/.test(v)) throw new Error(`${f.label} must be a number (use a dot for decimals)`);
      out[f.name] = f.name === "count" ? Number(v) : v;  // money/FTE stay exact decimal strings
    }
    else out[f.name] = f.kind === "currency" ? v.toUpperCase() : v;
  }
  return out;
}

export function describe(change_type: string, params: Record<string, unknown>): string {
  const p = params as Record<string, string | string[] | number | null>;
  const ids = Array.isArray(p.employee_ids) ? `${p.employee_ids.length} employee${p.employee_ids.length === 1 ? "" : "s"}` : "";
  switch (change_type) {
    case "add_headcount": case "create_positions":
      return `${p.count} × ${p.job_title} in ${p.business_unit}/${p.department} (${p.country}) at ${p.base_salary} ${p.currency_code}, FTE ${p.fte}`;
    case "remove_employees": return `Remove ${ids}${p.exit_cost ? `, exit cost ${p.exit_cost} ${p.exit_cost_currency} each` : ""}`;
    case "remove_position": return `Remove position ${p.position_id}`;
    case "salary_change": return `${p.pct}% salary change for ${ids}`;
    case "fte_change": return `${p.employee_id} to FTE ${p.fte}`;  // one change per person
    case "move_org": return `Move ${ids} to ${p.business_unit}/${p.division}/${p.department}`;
    case "change_allocation": return `Move ${ids} to ${p.country} / ${p.legal_entity}`;
    case "reduce_contractor_spend": return `Cut ${p.engagement_id} spend by ${p.pct}%`;
    case "replace_external": return `Replace ${p.engagement_id} with ${p.job_title} at ${p.base_salary} ${p.currency_code}`;
    default: return change_type;
  }
}
