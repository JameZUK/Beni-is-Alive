// Tiny hand-rolled SVG sparkline (no chart library).
export function Sparkline({
  values,
  height = 48,
  color = 'var(--accent)',
  label,
  min,
  max,
  area = true,
}: {
  values: number[];
  height?: number;
  color?: string;
  label: string;
  min?: number;
  max?: number;
  area?: boolean;
}) {
  const W = 300;
  const H = height;
  const n = values.length;
  if (n < 2) {
    return (
      <svg className="sparkline" viewBox={`0 0 ${W} ${H}`} height={H} role="img" aria-label={`${label}: not enough data yet`} preserveAspectRatio="none">
        <line x1="0" x2={W} y1={H - 1} y2={H - 1} stroke="var(--border-strong)" strokeDasharray="4 4" vectorEffect="non-scaling-stroke" />
      </svg>
    );
  }
  const lo = min ?? Math.min(...values);
  let hi = max ?? Math.max(...values);
  if (hi === lo) hi = lo + 1;
  const pad = 3;
  const x = (i: number) => (i / (n - 1)) * W;
  const y = (v: number) => pad + (1 - (v - lo) / (hi - lo)) * (H - pad * 2);
  const pts = values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ');
  const last = values[n - 1];
  return (
    <svg className="sparkline" viewBox={`0 0 ${W} ${H}`} height={H} role="img" aria-label={`${label}: latest ${last}`} preserveAspectRatio="none">
      {area && <polygon points={`0,${H} ${pts} ${W},${H}`} fill={color} fillOpacity="0.14" />}
      <polyline points={pts} fill="none" stroke={color} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}
