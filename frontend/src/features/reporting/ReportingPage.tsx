import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, fetchCostCurrencies } from "../../api/client";
import { money, num } from "../../components/metrics";
import { downloadReport, fetchCatalogue, runReport, type Column, type Drill, type ReportDef, type ReportTable, type Row } from "./api";

const input = "mt-1 block border border-line rounded px-2 py-1.5 bg-white";
const btn = "border border-line rounded px-3 py-1.5 bg-white hover:bg-surface-muted disabled:opacity-60";

function show(col: Column, v: unknown, ccy: string): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (col.type === "money") return money(String(v), ccy);
  if (col.type === "number") return num(String(v), 2).replace(/\.00$/, "");
  return String(v);
}

function Param({ def, value, onChange, currencies }: { def: ReportDef["params"][number]; value: string; onChange: (v: string) => void; currencies: string[] }) {
  const label = def.required ? `${def.label} (required)` : def.label;
  if (def.kind === "select") return <label className="text-sm">{label}<select className={input} value={value} onChange={(e) => onChange(e.target.value)}>
    {!def.required && <option value="">default</option>}{def.options.map((o) => <option key={o} value={o}>{o.replace(/_/g, " ")}</option>)}</select></label>;
  if (def.kind === "currency") return <label className="text-sm">{label}<select className={input} value={value || currencies[0]} onChange={(e) => onChange(e.target.value)}>
    {currencies.map((c) => <option key={c}>{c}</option>)}</select></label>;
  return <label className="text-sm">{label}<input type={def.kind === "date" ? "date" : "text"} maxLength={100} className={input} value={value} onChange={(e) => onChange(e.target.value)} /></label>;
}

export function ReportingPage() {
  const [catalogue, setCatalogue] = useState<ReportDef[] | null>(null);
  const [currencies, setCurrencies] = useState<string[]>(["USD"]);
  const [key, setKey] = useState("");
  const [params, setParams] = useState<Record<string, string>>({});
  const [table, setTable] = useState<ReportTable | null>(null);
  const [trail, setTrail] = useState<{ key: string; params: Record<string, string> }[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);
  const gen = useRef(0);

  useEffect(() => {
    fetchCatalogue().then((c) => { setCatalogue(c); if (c.length) setKey(c[0].key); })
      .catch((e: unknown) => setError(e instanceof ApiError ? e.message : "Could not load reports."));
    fetchCostCurrencies().then((c) => setCurrencies(c.allowed.includes("USD") ? c.allowed : [c.default, ...c.allowed])).catch(() => setError("Could not load reporting currencies."));
  }, []);

  const def = catalogue?.find((r) => r.key === key);
  async function execute(k: string, p: Record<string, string>) {
    const mine = ++gen.current;
    setBusy(true); setError(null);
    try { const t = await runReport(k, p); if (mine === gen.current) setTable(t); }
    catch (e) { if (mine === gen.current) { setTable(null); setError(e instanceof ApiError ? e.message : "Could not run the report."); } }
    finally { if (mine === gen.current) setBusy(false); }
  }
  const onRun = (e: FormEvent) => { e.preventDefault(); setTrail([]); void execute(key, params); };
  const pick = (k: string) => { gen.current += 1; setBusy(false); setKey(k); setParams({}); setTable(null); setTrail([]); setError(null); };
  // Drill-down and Back work from the table that is displayed (its key and params), never from the form state.
  const drill = (d: Drill) => {
    if (busy || !table) return;
    setTrail((t) => [...t, { key: table.key, params: table.params }]);
    setKey(d.report); setParams(d.params); void execute(d.report, d.params);
  };
  const back = () => {
    const prev = trail[trail.length - 1];
    if (busy || !prev) return;
    setTrail((t) => t.slice(0, -1)); setKey(prev.key); setParams(prev.params); void execute(prev.key, prev.params);
  };
  async function download(format: "csv" | "xlsx" | "pdf") {
    if (busy || exporting || !table) return;
    setError(null); setExporting(true);
    try { await downloadReport(table.key, table.params, format); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Export failed."); }
    finally { setExporting(false); }
  }

  const ccy = table?.params.currency ?? params.currency ?? "USD";
  return (
    <section>
      <h2 className="text-xl font-semibold">Reporting</h2>
      <p className="mt-1 text-sm text-ink-2">Reports show what your role may see. Exports contain exactly the rows on screen and are recorded in the audit log.</p>
      {error && <p role="alert" className="mt-3 text-danger">{error}</p>}
      {catalogue && (
        <form onSubmit={onRun} className="mt-3 bg-white border border-line rounded-lg p-4 flex flex-wrap gap-4 items-end" aria-label="Report options">
          <label className="text-sm">Report
            <select className={input} value={key} onChange={(e) => pick(e.target.value)}>{catalogue.map((r) => <option key={r.key} value={r.key}>{r.title}</option>)}</select></label>
          {def?.params.map((d) => <Param key={`${key}-${d.name}`} def={d} currencies={currencies} value={params[d.name] ?? ""} onChange={(v) => setParams((p) => ({ ...p, [d.name]: v }))} />)}
          <button className="bg-brand hover:bg-brand-hover text-white rounded px-4 py-1.5 font-medium disabled:opacity-60" disabled={busy}>{busy ? "Running…" : "Run report"}</button>
          {def && <p className="w-full text-xs text-ink-2">{def.description}</p>}
        </form>)}
      {!table && trail.length > 0 && <p className="mt-3"><button type="button" className="underline text-sm" onClick={back} disabled={busy}>← Back to previous report</button></p>}
      <p role="status" className="sr-only">{busy ? "Running report" : table ? `${table.title}: ${table.total} rows` : ""}</p>
      {table && (
        <div className="mt-4" aria-busy={busy}>
          <div className="flex flex-wrap items-center gap-3">
            <h2 className="text-lg font-semibold">{table.title}</h2>
            {trail.length > 0 && <button type="button" className="underline text-sm" onClick={back} disabled={busy}>← Back to previous report</button>}
            <span className="text-sm text-ink-2">{table.total.toLocaleString("en-GB")} row(s) as at {table.as_at}</span>
            {def?.exportable && table.key === key && <span className="ml-auto flex gap-2" role="group" aria-label="Export">
              {(["csv", "xlsx", "pdf"] as const).map((f) => <button key={f} type="button" className={btn} disabled={busy || exporting} onClick={() => void download(f)}>Export {f.toUpperCase()}</button>)}</span>}
          </div>
          {table.notes.map((n) => <p key={n} className="mt-1 text-xs text-ink-2">{n}</p>)}
          {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- a scrollable region must be focusable so keyboard users can scroll it (WCAG 2.1.1) */}
          <div className="mt-2 overflow-x-auto bg-white border border-line rounded-lg max-h-[70vh]" tabIndex={0} role="region" aria-label={`${table.title} results`}>
            <table className="w-full text-sm">
              <caption className="sr-only">{table.title}</caption>
              <thead className="bg-surface-muted text-left text-ink-2 sticky top-0"><tr>
                {table.columns.map((c) => <th key={c.key} scope="col" className={`px-3 py-2 font-medium ${c.type === "text" || c.type === "date" ? "" : "text-right"}`}>{c.label}</th>)}</tr></thead>
              <tbody>
                {table.rows.length === 0 && <tr><td colSpan={table.columns.length} className="px-3 py-6 text-center text-ink-2">No rows for these options.</td></tr>}
                {table.rows.map((r: Row, i) => (
                  <tr key={i} className={`border-t border-line ${r.drill ? "hover:bg-surface-muted" : ""}`}>
                    {table.columns.map((c, ci) => {
                      const text = show(c, r[c.key], ccy);
                      const right = c.type === "number" || c.type === "money";
                      return ci === 0 && r.drill
                        ? <th key={c.key} scope="row" className="px-3 py-2 text-left font-medium"><button type="button" className="underline" disabled={busy} aria-label={`${text}: open employee listing`} onClick={() => drill(r.drill as Drill)}>{text}</button></th>
                        : <td key={c.key} className={`px-3 py-2 ${right ? "text-right tabular-nums" : ""}`}>{text}</td>;
                    })}
                  </tr>))}
                {table.total_row && (
                  <tr className="border-t-2 border-line font-semibold bg-surface-muted">
                    {table.columns.map((c, ci) => ci === 0
                      ? <th key={c.key} scope="row" className="px-3 py-2 text-left">{String(table.total_row?.[c.key] ?? "Total")}</th>
                      : <td key={c.key} className={`px-3 py-2 ${c.type === "number" || c.type === "money" ? "text-right tabular-nums" : ""}`}>
                        {table.total_row?.[c.key] === undefined ? "" : show(c, table.total_row[c.key], ccy)}</td>)}</tr>)}
              </tbody>
            </table>
          </div>
          {table.truncated && <p className="mt-1 text-xs text-warning">Showing the first {table.rows.length.toLocaleString("en-GB")} of {table.total.toLocaleString("en-GB")} rows; narrow the filters.</p>}
        </div>)}
    </section>
  );
}
