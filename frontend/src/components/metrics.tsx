import type { ReactNode } from "react";

/** Format an amount string in a currency; non-numbers show as a dash, never as zero. */
export const money = (v: string, ccy: string) => {
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  try { return new Intl.NumberFormat("en-GB", { style: "currency", currency: ccy, maximumFractionDigits: 0 }).format(n); } catch { return `${n.toFixed(0)} ${ccy}`; }
};
export const num = (v: string | number, dp = 0) => {
  const n = Number(v);
  return Number.isFinite(n) ? n.toLocaleString("en-GB", { maximumFractionDigits: dp, minimumFractionDigits: dp }) : "—";
};

export function Tile({ label, value, note, tone }: { label: string; value: ReactNode; note?: ReactNode; tone?: "warn" }) {
  return (
    <div className="bg-white border border-line rounded-lg p-4 min-w-0">
      <p className="text-sm text-ink-2">{label}</p>
      <p className={`mt-1 text-lg md:text-2xl font-semibold break-words ${tone === "warn" ? "text-warning" : ""}`}>{value}</p>
      {note && <p className="mt-1 text-xs text-ink-2">{note}</p>}
    </div>
  );
}

export const Section = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className="mt-6" aria-label={title}><h2 className="text-lg font-semibold">{title}</h2>{children}</section>
);

export const Unavailable = ({ text }: { text: string }) => (
  <p className="mt-2 text-sm text-ink-2 bg-white border border-dashed border-line rounded-lg p-3">{text}</p>
);

export const TileGrid = ({ children }: { children: ReactNode }) => (
  <div className="mt-2 grid gap-3 grid-cols-2 lg:grid-cols-4">{children}</div>
);
