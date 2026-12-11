/** Drill-down filter state for budget vs actual: several codes per dimension (OR within, AND across). */
export type Dim = "business_unit" | "division" | "department" | "legal_entity" | "country" | "cost_centre" | "category";
export type Filters = Partial<Record<Dim, string[]>>;

export const DIMS: { dim: Dim; label: string; slug?: string }[] = [
  { dim: "business_unit", label: "Business unit", slug: "business-units" }, { dim: "division", label: "Division", slug: "divisions" },
  { dim: "department", label: "Department", slug: "departments" }, { dim: "legal_entity", label: "Entity", slug: "legal-entities" },
  { dim: "country", label: "Country", slug: "countries" }, { dim: "cost_centre", label: "Cost centre", slug: "cost-centres" },
  { dim: "category", label: "Category" },
];
export const CATEGORIES = ["employee_cost", "external_cost", "recruitment_cost", "other"];
/** Next level down when drilling from a grouping. */
export const CHILD: Partial<Record<Dim, Dim>> = { business_unit: "division", division: "department" };

export function toggleValue(f: Filters, dim: Dim, code: string): Filters {
  const cur = f[dim] ?? [];
  const next = cur.includes(code) ? cur.filter((c) => c !== code) : [...cur, code];
  const { [dim]: _drop, ...rest } = f; // eslint-disable-line @typescript-eslint/no-unused-vars
  return next.length ? { ...rest, [dim]: next } : rest;
}
export const setValues = (f: Filters, dim: Dim, codes: string[]): Filters => {
  const { [dim]: _drop, ...rest } = f; // eslint-disable-line @typescript-eslint/no-unused-vars
  return codes.length ? { ...rest, [dim]: codes } : rest;
};
export const activeCount = (f: Filters): number => Object.values(f).reduce((n, v) => n + (v?.length ?? 0), 0);

/** Query string pairs: a repeated parameter per selected code. */
export function filterParams(f: Filters): [string, string][] {
  return (Object.entries(f) as [Dim, string[]][]).flatMap(([dim, codes]) => codes.map((c): [string, string] => [dim, c]));
}
