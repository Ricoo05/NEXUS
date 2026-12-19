/**
 * Honest quota meter.
 *
 * A percentage arc (with 20% / 10% handoff ticks) is rendered ONLY when the backend supplies real
 * quota telemetry. Otherwise it shows an UNKNOWN pill and an indeterminate pulse bar — never a
 * guessed number.
 */
interface Props {
  pct: number | null | undefined;
  warnPct?: number;
  critPct?: number;
  color?: string;
  source?: string;
  confidence?: string;
}

const CX = 36;
const CY = 36;
const R = 28;
const START = 150; // degrees, arc sweeps 240° clockwise from lower-left
const SWEEP = 240;

function point(deg: number, radius = R): [number, number] {
  const rad = (deg * Math.PI) / 180;
  return [CX + radius * Math.cos(rad), CY + radius * Math.sin(rad)];
}

function arc(fromPct: number, toPct: number): string {
  const a0 = START + (SWEEP * fromPct) / 100;
  const a1 = START + (SWEEP * toPct) / 100;
  const [x0, y0] = point(a0);
  const [x1, y1] = point(a1);
  const large = a1 - a0 > 180 ? 1 : 0;
  return `M ${x0.toFixed(2)} ${y0.toFixed(2)} A ${R} ${R} 0 ${large} 1 ${x1.toFixed(2)} ${y1.toFixed(2)}`;
}

export function QuotaMeter({ pct, warnPct = 20, critPct = 10, color = '#34D399', source, confidence }: Props) {
  if (pct == null || Number.isNaN(pct)) {
    return (
      <div data-testid="quota-unknown" className="space-y-1.5">
        <div className="flex items-center gap-2">
          <span className="rounded-sm border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-amber-300">
            UNKNOWN
          </span>
          <span className="text-[10px] text-zinc-500">no real quota telemetry</span>
        </div>
        <div role="progressbar" aria-label="Quota unknown" aria-valuetext="unknown" className="relative h-1 w-full overflow-hidden rounded-full bg-surface-border">
          <div className="animate-indeterminate absolute inset-y-0 w-2/5 rounded-full bg-zinc-600/70" />
        </div>
      </div>
    );
  }
  const value = Math.min(100, Math.max(0, pct));
  const tone = value < critPct ? '#ef4444' : value < warnPct ? '#f59e0b' : color;
  const ticks = [
    { at: warnPct, label: `${warnPct}%` },
    { at: critPct, label: `${critPct}%` },
  ];
  return (
    <div data-testid="quota-known" className="flex items-center gap-3">
      <svg width="72" height="62" viewBox="0 0 72 62" role="img" aria-label={`Quota remaining ${value}%`}>
        <path d={arc(0, 100)} fill="none" stroke="#20242B" strokeWidth="5" strokeLinecap="round" />
        {value > 0 && <path d={arc(0, value)} fill="none" stroke={tone} strokeWidth="5" strokeLinecap="round" />}
        {ticks.map((t) => {
          const [x0, y0] = point(START + (SWEEP * t.at) / 100, R - 5);
          const [x1, y1] = point(START + (SWEEP * t.at) / 100, R + 5);
          return <line key={t.at} x1={x0} y1={y0} x2={x1} y2={y1} stroke="#e4e4e7" strokeOpacity="0.7" strokeWidth="1.2" />;
        })}
        <text x={CX} y={CY + 4} textAnchor="middle" className="fill-zinc-100 font-mono text-[13px] font-semibold">
          {Math.round(value)}%
        </text>
      </svg>
      <div className="space-y-0.5 font-mono text-[10px] text-zinc-500">
        <div>ticks: {warnPct}% warn · {critPct}% handoff</div>
        <div>{confidence ?? 'unknown'} / {source ?? 'unknown'}</div>
      </div>
    </div>
  );
}
