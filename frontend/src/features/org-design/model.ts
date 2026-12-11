/** Pure helpers for the organisation design page (tree rows, change forms, comparison filters). */
import type { Change, CompareRow, Level, OrgNode } from "./api";

export const LEVEL_LABEL: Record<Level, string> = {
  group: "Group", business_unit: "Business unit", division: "Division", department: "Department",
};
export const PARENT: Partial<Record<Level, Level>> = { division: "business_unit", department: "division" };

export const nodeKey = (n: { level: Level; code: string }) => `${n.level}:${n.code}`;

export interface TreeRow { node: OrgNode; depth: number; expandable: boolean; expanded: boolean }

/** Depth-first rows for a collapsible tree table; children show only under expanded nodes. */
export function visibleRows(root: OrgNode, expanded: ReadonlySet<string>): TreeRow[] {
  const out: TreeRow[] = [];
  const walk = (n: OrgNode, depth: number) => {
    const open = expanded.has(nodeKey(n));
    out.push({ node: n, depth, expandable: n.children.length > 0, expanded: open });
    if (open) n.children.forEach((c) => walk(c, depth + 1));
  };
  walk(root, 0);
  return out;
}

export function toggle(set: ReadonlySet<string>, key: string): Set<string> {
  const next = new Set(set);
  if (next.has(key)) next.delete(key); else next.add(key);
  return next;
}

/** Keys of every node down to (and including) a level, to expand the tree that far. */
export function keysTo(root: OrgNode, last: Level): Set<string> {
  const order: Level[] = ["group", "business_unit", "division", "department"];
  const stop = order.indexOf(last);
  const out = new Set<string>();
  const walk = (n: OrgNode) => {
    if (order.indexOf(n.level) < stop) { out.add(nodeKey(n)); n.children.forEach(walk); }
  };
  walk(root);
  return out;
}

export function filterCompare(rows: CompareRow[], changedOnly: boolean): CompareRow[] {
  return changedOnly ? rows.filter((r) => !(r.status.length === 1 && r.status[0] === "unchanged")) : rows;
}

/** Difference proposed − live for a numeric figure; null when either side lacks it. */
export function delta(a: string | number | null | undefined, b: string | number | null | undefined): number | null {
  if (a === null || a === undefined || b === null || b === undefined) return null;
  return Math.round((Number(b) - Number(a)) * 1000) / 1000;
}

export type FieldKind = "level" | "movable" | "code" | "name" | "ids" | "employee";
export interface ChangeField { name: string; label: string; kind: FieldKind; optional?: boolean }
export interface ChangeDef { label: string; fields: ChangeField[]; help: string }

export const CHANGE_TYPES: Record<string, ChangeDef> = {
  move_unit: { label: "Move a division or department", help: "Its people, positions and vacancies move with it.",
    fields: [{ name: "level", label: "Level", kind: "movable" }, { name: "code", label: "Unit code", kind: "code" },
      { name: "parent_code", label: "New parent code", kind: "code" }] },
  merge_unit: { label: "Merge two units", help: "Everything in the first unit moves into the second; the first unit goes.",
    fields: [{ name: "level", label: "Level", kind: "level" }, { name: "code", label: "Unit code", kind: "code" },
      { name: "into_code", label: "Merge into code", kind: "code" }] },
  add_unit: { label: "Add a unit", help: "A new, empty unit. Business units take no parent.",
    fields: [{ name: "level", label: "Level", kind: "level" }, { name: "code", label: "New code", kind: "code" },
      { name: "name", label: "Name", kind: "name" }, { name: "parent_code", label: "Parent code", kind: "code", optional: true }] },
  rename_unit: { label: "Rename a unit", help: "",
    fields: [{ name: "level", label: "Level", kind: "level" }, { name: "code", label: "Unit code", kind: "code" },
      { name: "name", label: "New name", kind: "name" }] },
  remove_unit: { label: "Remove an empty unit", help: "Only once nothing is left in it.",
    fields: [{ name: "level", label: "Level", kind: "level" }, { name: "code", label: "Unit code", kind: "code" }] },
  move_positions: { label: "Move positions to a department", help: "Approved positions; their holders and open vacancies move too.",
    fields: [{ name: "position_ids", label: "Position IDs (comma or space separated)", kind: "ids" },
      { name: "department_code", label: "Department code", kind: "code" }] },
  set_owner: { label: "Set SLT / ExCo owner", help: "Everyone in the unit is shown under this owner. Give one or both.",
    fields: [{ name: "level", label: "Level", kind: "level" }, { name: "code", label: "Unit code", kind: "code" },
      { name: "slt_member_id", label: "SLT member employee ID", kind: "employee", optional: true },
      { name: "exco_id", label: "ExCo member employee ID", kind: "employee", optional: true }] },
};

/** Form values → API body. Throws with a message the form shows; the server re-checks everything. */
export function toBody(type: string, values: Record<string, string>): Record<string, unknown> {
  const def = CHANGE_TYPES[type];
  if (!def) throw new Error("Unknown change type");
  const body: Record<string, unknown> = { change_type: type };
  for (const f of def.fields) {
    const raw = (values[f.name] ?? "").trim();
    if (!raw) {
      if (f.optional) continue;
      throw new Error(`${f.label} is required`);
    }
    if (f.kind === "ids") {
      const ids = [...new Set(raw.split(/[\s,]+/).filter(Boolean))];
      if (!ids.length) throw new Error(`${f.label} is required`);
      body[f.name] = ids;
    } else if (f.kind === "code" && !/^[A-Za-z0-9_-]{1,50}$/.test(raw)) {
      throw new Error(`${f.label}: letters, digits, - and _ only`);
    } else {
      body[f.name] = raw;
    }
  }
  if (type === "set_owner" && !body.slt_member_id && !body.exco_id) throw new Error("Give an SLT member, an ExCo member or both");
  return body;
}

export function describe(c: Change): string {
  const p = c.params as Record<string, string | string[] | undefined>;
  const lvl = (l: unknown) => LEVEL_LABEL[(l as Level) ?? "group"]?.toLowerCase() ?? String(l);
  switch (c.change_type) {
    case "move_unit": return `Move ${lvl(p.level)} ${p.code} under ${p.parent_code}`;
    case "merge_unit": return `Merge ${lvl(p.level)} ${p.code} into ${p.into_code}`;
    case "add_unit": return `Add ${lvl(p.level)} ${p.code} “${p.name}”${p.parent_code ? ` under ${p.parent_code}` : ""}`;
    case "rename_unit": return `Rename ${lvl(p.level)} ${p.code} to “${p.name}”`;
    case "remove_unit": return `Remove ${lvl(p.level)} ${p.code}`;
    case "move_positions": {
      const ids = (p.position_ids as string[]) ?? [];
      return `Move ${ids.length} position(s) to ${p.department_code}: ${ids.slice(0, 5).join(", ")}${ids.length > 5 ? "…" : ""}`;
    }
    case "set_owner": return `Set owner of ${lvl(p.level)} ${p.code}:${p.slt_member_id ? ` SLT ${p.slt_member_id}` : ""}${p.exco_id ? ` ExCo ${p.exco_id}` : ""}`;
    default: return c.change_type;
  }
}
