import { useMemo, useRef, useState } from "react";

export interface Series { key: string; label: string; color: string; dashed?: boolean; values: (number | null)[] }

const W = 640, H = 240, M = { t: 12, r: 16, b: 28, l: 56 };

function niceMax(v: number): number {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  const n = v / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
}

/** Multi-series line chart: single y-axis from zero, crosshair snapping to the month, one tooltip listing every series. */
export function LineChart({ periods, series, fmt, fmtAxis }: {
  periods: string[]; series: Series[]; fmt: (n: number) => string; fmtAxis: (n: number) => string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const { x, y, max } = useMemo(() => {
    const all = series.flatMap((s) => s.values.filter((v): v is number => v !== null));
    const max = niceMax(Math.max(...all, 0));
    const iw = W - M.l - M.r, ih = H - M.t - M.b;
    return { max, x: (i: number) => M.l + (periods.length <= 1 ? iw / 2 : (i / (periods.length - 1)) * iw), y: (v: number) => M.t + ih - (v / max) * ih };
  }, [periods, series]);
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * max);

  const locate = (clientX: number) => {
    const r = svgRef.current!.getBoundingClientRect();
    const px = ((clientX - r.left) / r.width) * W;
    let best = 0, bd = Infinity;
    periods.forEach((_, i) => { const d = Math.abs(x(i) - px); if (d < bd) { bd = d; best = i; } });
    setHover(best);
  };
  const path = (s: Series) => {
    let d = "", pen = false;
    s.values.forEach((v, i) => { if (v === null) { pen = false; return; } d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`; pen = true; });
    return d;
  };
  const label = (p: string) => { const [yy, mm] = p.split("-"); return new Date(Number(yy), Number(mm) - 1, 1).toLocaleString("en-GB", { month: "short" }); };

  return (
    <div className="viz-root relative">
      <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {series.map((s) => (
          <li key={s.key} className="flex items-center gap-1.5">
            <svg width="22" height="8" aria-hidden><line x1="0" y1="4" x2="22" y2="4" stroke={s.color} strokeWidth="2" strokeDasharray={s.dashed ? "4 3" : undefined} /></svg>
            <span className="text-ink-2">{s.label}</span>
          </li>))}
      </ul>
      <svg ref={svgRef} viewBox={`0 0 ${W} ${H}`} className="w-full h-auto touch-none" role="img"
        aria-label={`Monthly ${series.map((s) => s.label).join(", ")}`}
        onPointerMove={(e) => locate(e.clientX)} onPointerLeave={() => setHover(null)}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={M.l} x2={W - M.r} y1={y(t)} y2={y(t)} stroke="var(--viz-grid)" strokeWidth="1" />
            <text x={M.l - 8} y={y(t)} textAnchor="end" dominantBaseline="middle" fontSize="10" fill="var(--viz-axis)">{fmtAxis(t)}</text>
          </g>))}
        {periods.map((p, i) => (i % Math.ceil(periods.length / 12) === 0 &&
          <text key={p} x={x(i)} y={H - 8} textAnchor="middle" fontSize="10" fill="var(--viz-axis)">{label(p)}</text>))}
        {series.map((s) => <path key={s.key} d={path(s)} fill="none" stroke={s.color} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" strokeDasharray={s.dashed ? "5 4" : undefined} />)}
        {hover !== null && (
          <g>
            <line x1={x(hover)} x2={x(hover)} y1={M.t} y2={H - M.b} stroke="var(--viz-axis)" strokeWidth="1" strokeDasharray="2 2" />
            {series.map((s) => { const v = s.values[hover]; return v === null ? null :
              <circle key={s.key} cx={x(hover)} cy={y(v)} r="4" fill={s.color} stroke="var(--viz-surface)" strokeWidth="2" />; })}
          </g>)}
      </svg>
      {hover !== null && (
        <div className="viz-tip" style={{ left: `${Math.min((x(hover) / W) * 100, 70)}%`, top: 28 }} role="tooltip">
          <div className="text-ink-2">{periods[hover]}</div>
          {series.map((s) => (
            <div key={s.key} className="flex items-center gap-2">
              <svg width="14" height="6" aria-hidden><line x1="0" y1="3" x2="14" y2="3" stroke={s.color} strokeWidth="2" strokeDasharray={s.dashed ? "3 2" : undefined} /></svg>
              <span className="font-semibold tabular-nums">{s.values[hover] === null ? "—" : fmt(s.values[hover] as number)}</span>
              <span className="text-ink-2">{s.label}</span>
            </div>))}
        </div>)}
    </div>
  );
}
