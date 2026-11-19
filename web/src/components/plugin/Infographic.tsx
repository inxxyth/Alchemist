// Inline-SVG infographics for the Alan overview.
//
// No chart library, no canvas, no external asset: the geometry comes from the
// pure helpers in `lib/plugin.ts` (pinned by the node-env vitest suite) and
// every chart carries an accessible label plus a non-visual fallback. Day 1
// has no live series, so the empty states are the real states.

import {
  barLayout,
  donutSegments,
  seriesClass,
  sparklinePath,
} from "../../lib/plugin";

interface ChartProps {
  values: number[];
  label: string;
}

function safeSize(value: number): number {
  return Math.max(1, Number.isFinite(value) ? value : 1);
}

function NoData({ label }: { label: string }) {
  return (
    <p className="muted alan-chart-empty" data-testid="alan-infographic">
      {label}: no data yet.
    </p>
  );
}

export function Sparkline({
  values,
  label,
  width = 220,
  height = 48,
  rtl = false,
}: ChartProps & { width?: number; height?: number; rtl?: boolean }) {
  const w = safeSize(width);
  const h = safeSize(height);
  const path = sparklinePath(values, w, h, rtl);
  if (!path) return <NoData label={label} />;
  return (
    <svg
      className="alan-sparkline"
      width={w}
      height={h}
      viewBox={`0 0 ${w} ${h}`}
      role="img"
      aria-label={label}
      data-testid="alan-infographic"
    >
      <title>{label}</title>
      <path d={path} className={`alan-series ${seriesClass(0)}`} />
    </svg>
  );
}

export function BarChart({
  values,
  label,
  labels,
  width = 260,
  height = 96,
  gap = 6,
  rtl = false,
}: ChartProps & {
  labels?: string[];
  width?: number;
  height?: number;
  gap?: number;
  rtl?: boolean;
}) {
  const w = safeSize(width);
  const h = safeSize(height);
  const bars = barLayout(values, w, h, gap, rtl);
  if (bars.length === 0) return <NoData label={label} />;
  return (
    <figure className="alan-figure">
      <svg
        width={w}
        height={h}
        viewBox={`0 0 ${w} ${h}`}
        role="img"
        aria-label={label}
        data-testid="alan-infographic"
      >
        <title>{label}</title>
        {bars.map((bar) => (
          <rect
            key={bar.index}
            x={bar.x}
            y={bar.y}
            width={bar.width}
            height={bar.height}
            rx={2}
            className={`alan-bar ${seriesClass(bar.index)}`}
          />
        ))}
      </svg>
      <details className="alan-fallback">
        <summary>Table fallback</summary>
        <table>
          <caption>{label}</caption>
          <thead>
            <tr>
              <th scope="col">Series</th>
              <th scope="col">Value</th>
            </tr>
          </thead>
          <tbody>
            {bars.map((bar) => (
              <tr key={bar.index}>
                <th scope="row">{labels?.[bar.index] ?? `Item ${bar.index + 1}`}</th>
                <td>{bar.value}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}

export function Donut({
  values,
  label,
  size = 96,
  thickness = 14,
}: ChartProps & { size?: number; thickness?: number; labels?: string[] }) {
  const box = safeSize(size);
  const band = Math.min(Math.max(1, thickness), box / 2);
  const radius = (box - band) / 2;
  const segments = donutSegments(values, radius);
  if (segments.length === 0) return <NoData label={label} />;
  const centre = box / 2;
  return (
    <svg
      width={box}
      height={box}
      viewBox={`0 0 ${box} ${box}`}
      role="img"
      aria-label={label}
      data-testid="alan-infographic"
    >
      <title>{label}</title>
      <g transform={`rotate(-90 ${centre} ${centre})`}>
        {segments.map((segment) => (
          <circle
            key={segment.index}
            cx={centre}
            cy={centre}
            r={radius}
            strokeWidth={band}
            strokeDasharray={segment.dashArray}
            strokeDashoffset={segment.dashOffset}
            className={`alan-donut-segment ${seriesClass(segment.index)}`}
          />
        ))}
      </g>
    </svg>
  );
}
