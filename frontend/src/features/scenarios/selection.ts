/** Helpers for the employee multi-select: the form stores selected ids as one comma-separated string. */
export const parseIds = (v: string): string[] => [...new Set(v.split(/[\s,;]+/).filter(Boolean))];
export const joinIds = (ids: string[]): string => ids.join(", ");

export function toggleId(ids: string[], id: string): string[] {
  return ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id];
}
/** Select every shown id, or (when all are already selected) deselect them; ids outside the shown set are kept. */
export function toggleAll(ids: string[], shown: string[]): string[] {
  const all = shown.every((s) => ids.includes(s));
  return all ? ids.filter((i) => !shown.includes(i)) : [...ids, ...shown.filter((s) => !ids.includes(s))];
}
