const MAX = 999999999999.99; // Numeric(14,2) column
const DECIMAL = /^\d+(\.\d{1,2})?$/;

/** Client-side mirror of the API rule: both bounds or neither, positive plain decimals, min <= max. Returns an error or null. */
export function checkSalaryRange(min: string, max: string): string | null {
  const lo = min.trim(), hi = max.trim();
  if (!lo && !hi) return null; // clearing the range
  if (!lo || !hi) return "Give both a minimum and a maximum, or leave both empty to clear the range.";
  if (!DECIMAL.test(lo) || !DECIMAL.test(hi)) return "Salary bounds must be numbers in digits only, without commas (up to 2 decimals).";
  const a = Number(lo), b = Number(hi);
  if (a <= 0 || b <= 0) return "Salary bounds must be greater than zero.";
  if (a > MAX || b > MAX) return "Salary bounds are too large.";
  if (a > b) return "The minimum must not exceed the maximum.";
  return null;
}
