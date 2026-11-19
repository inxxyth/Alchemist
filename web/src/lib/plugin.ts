// Pure helpers for the Alan plugin shell (Day 1).
//
// Everything here is free of React, DOM and network access so the node-env
// vitest suite can pin the numbers that reach an inline SVG. Day 1 renders no
// live data: the geometry helpers are exercised by empty and placeholder
// series, and every copy string lives here so the shell and the tests cannot
// drift apart.

export type PluginVariant = "plugin" | "chat";

export type PluginTabId = "overview" | "alan" | "workbench";

export interface PluginTab {
  id: PluginTabId;
  label: string;
}

/** Overview is the default tab on both `/plugin` and `/chat`. */
export const DEFAULT_TAB: PluginTabId = "overview";

export const PLUGIN_TABS: readonly PluginTab[] = [
  { id: "overview", label: "Overview" },
  { id: "alan", label: "Alan" },
  { id: "workbench", label: "Workbench" },
];

/**
 * `/chat` is the standalone surface: same Overview + Alan panels, no host
 * workbench because there is no host chrome around it.
 */
export const CHAT_TABS: readonly PluginTab[] = PLUGIN_TABS.filter(
  (tab) => tab.id !== "workbench",
);

export function tabsFor(variant: PluginVariant): readonly PluginTab[] {
  return variant === "chat" ? CHAT_TABS : PLUGIN_TABS;
}

// ---------------------------------------------------------------------------
// Copy. Kept as constants: the acceptance test pins the greeting exactly.
// ---------------------------------------------------------------------------

export const ALAN_GREETING = "Good morning. Here is what needs you today.";

export const ALAN_GREETING_DETAIL =
  "Every tile below is a row count from the school's data. A zero is a real zero.";

export const ALAN_GUARDRAIL =
  "Alan reads, explains, renders and proposes — nothing is sent without human approval.";

export const ALAN_NOTHING_STAGED = "Nothing is staged yet.";

export const ALAN_NOTHING_STAGED_DETAIL =
  "Approvals appear here only after a named human stages the action. Alan cannot approve or execute anything.";

export const ALAN_NO_DATA = "The overview returned no data.";

export const ALAN_VOICE_SEAM =
  "Push-to-talk arrives with the voice slice; voice cannot approve anything.";

export const ALAN_COMPOSER_SEAM =
  "Nothing is sent. Alan reads, cites and proposes.";

export interface AlanTile {
  label: string;
  detail: string;
}

/** The four Overview tiles from PLAN §5.1, without invented counts. */
export const ALAN_TILES: readonly AlanTile[] = [
  { label: "Work today", detail: "agent runs since 00:00 GST" },
  { label: "Needs you", detail: "actions pending human approval" },
  { label: "Files", detail: "artifacts in the school workspace" },
  { label: "Hours returned", detail: "from the ROI ledger" },
];

export interface WorkbenchLink {
  to: string;
  label: string;
  detail: string;
}

/** Existing routes only. Workbench never embeds a page in an iframe. */
export const WORKBENCH_LINKS: readonly WorkbenchLink[] = [
  { to: "/", label: "Dashboard", detail: "Connector health, ROI and the approval queue." },
  { to: "/artifacts", label: "Artifacts", detail: "Rendered files with counts, citations and download." },
  { to: "/agent", label: "Agent", detail: "Read/propose run trace with evidence and refusals." },
  { to: "/attendance", label: "Attendance", detail: "Scan, stage and track outreach." },
  { to: "/clinic", label: "Clinic", detail: "Closed episodes, medication gate and follow-ups." },
  { to: "/compliance", label: "Compliance", detail: "Policy-grounded safeguarding review." },
  { to: "/grading", label: "Grading desk", detail: "Evidence-backed moderation and publish." },
  { to: "/curriculum", label: "Curriculum", detail: "Standards alignment and gap analysis." },
  { to: "/substitutes", label: "Substitutes", detail: "Cover ranking and dispatch drafts." },
  { to: "/executive", label: "Executive", detail: "Grounded answers for leadership." },
  { to: "/sinker", label: "Portal sinker", detail: "Portal prepare and readback staging." },
  { to: "/approvals", label: "Approvals", detail: "The human gate for every external action." },
  { to: "/audit", label: "Audit", detail: "Decisions, refusals and side effects." },
  { to: "/graph", label: "Graph", detail: "Student → RiskFlag → Standard → Policy." },
  { to: "/templates", label: "Templates", detail: "School template versions, sample upload and rollback." },
];

// ---------------------------------------------------------------------------
// Voice seam. Local state machine only — no microphone access on Day 1.
// ---------------------------------------------------------------------------

export type MicState = "idle" | "listening" | "thinking" | "speaking" | "muted";

export const MIC_STATES: readonly MicState[] = [
  "idle",
  "listening",
  "thinking",
  "speaking",
  "muted",
];

export const MIC_LABELS: Record<MicState, string> = {
  idle: "Idle",
  listening: "Listening",
  thinking: "Thinking",
  speaking: "Speaking",
  muted: "Muted",
};

/** Cycles Idle → Listening → Thinking → Speaking → Muted → Idle. */
export function nextMicState(current: MicState): MicState {
  const index = MIC_STATES.indexOf(current);
  if (index < 0) return "idle";
  return MIC_STATES[(index + 1) % MIC_STATES.length];
}

export function micStatusText(state: MicState): string {
  return `Voice: ${MIC_LABELS[state]}. No audio is captured in this build.`;
}

// ---------------------------------------------------------------------------
// SVG geometry.
// ---------------------------------------------------------------------------

function round(value: number, places = 2): number {
  const factor = 10 ** places;
  const rounded = Math.round(value * factor) / factor;
  // Normalise -0 so a path never renders "-0".
  return Object.is(rounded, -0) ? 0 : rounded;
}

function safeNumber(value: number, fallback = 0): number {
  return Number.isFinite(value) ? value : fallback;
}

function safeDimension(value: number): number {
  return Math.max(1, safeNumber(value, 1));
}

function safeGap(value: number): number {
  return Math.max(0, safeNumber(value, 0));
}

export interface Point {
  x: number;
  y: number;
}

/**
 * Maps a series onto a `width × height` box with y flipped for SVG.
 * Non-finite values are dropped: a missing reading is a gap, not a zero.
 * A single value is drawn at mid-height so it reads as "one data point".
 */
export function sparklinePoints(
  values: number[],
  width: number,
  height: number,
  rtl = false,
): Point[] {
  const w = safeDimension(width);
  const h = safeDimension(height);
  const series = values.filter((value) => Number.isFinite(value));
  if (series.length === 0) return [];
  const min = Math.min(...series);
  const max = Math.max(...series);
  const span = max - min;
  return series.map((value, index) => {
    const baseX = series.length === 1 ? w / 2 : (index / (series.length - 1)) * w;
    const x = rtl ? w - baseX : baseX;
    const y = span <= 0 ? h / 2 : h - ((value - min) / span) * h;
    return { x: round(x), y: round(y) };
  });
}

export function sparklinePath(
  values: number[],
  width: number,
  height: number,
  rtl = false,
): string {
  const points = sparklinePoints(values, width, height, rtl);
  if (points.length === 0) return "";
  return points
    .map((point, index) => `${index === 0 ? "M" : "L"} ${point.x} ${point.y}`)
    .join(" ");
}

export interface Bar {
  index: number;
  value: number;
  x: number;
  y: number;
  width: number;
  height: number;
}

/**
 * `values.length` bars from the inline-start edge, scaled to the largest
 * absolute value. Non-finite entries become zero-height bars so a row label
 * never shifts onto the wrong bar.
 */
export function barLayout(
  values: number[],
  width: number,
  height: number,
  gap = 4,
  rtl = false,
): Bar[] {
  const w = safeDimension(width);
  const h = safeDimension(height);
  if (values.length === 0) return [];
  const series = values.map((value) => safeNumber(value));
  const gapPx = safeGap(gap);
  const max = Math.max(...series.map((value) => Math.max(0, value)), 0);
  const gaps = gapPx * Math.max(0, series.length - 1);
  const barWidth = Math.max(0, (w - gaps) / series.length);
  return series.map((value, index) => {
    const ratio = max > 0 ? Math.max(0, value) / max : 0;
    const barHeight = ratio * h;
    const baseX = index * (barWidth + gapPx);
    return {
      index,
      value,
      x: round(rtl ? w - baseX - barWidth : baseX),
      y: round(h - barHeight),
      width: round(barWidth),
      height: round(barHeight),
    };
  });
}

export interface DonutSegment {
  index: number;
  value: number;
  fraction: number;
  startAngle: number;
  endAngle: number;
  dashArray: string;
  dashOffset: number;
}

/**
 * Stroke-dash segments for a pure-SVG donut. Angles are clockwise from 12
 * o'clock (the caller rotates the group by -90°). Negative values count as
 * zero and an empty/zero total yields no segments rather than NaN.
 */
export function donutSegments(values: number[], radius: number): DonutSegment[] {
  const r = Math.max(0, safeNumber(radius, 0));
  const circumference = 2 * Math.PI * r;
  const cleaned = values.map((value) => Math.max(0, safeNumber(value)));
  const total = cleaned.reduce((sum, value) => sum + value, 0);
  if (total <= 0 || circumference <= 0) return [];
  let cumulative = 0;
  return cleaned.map((value, index) => {
    const fraction = value / total;
    const start = cumulative;
    cumulative += fraction;
    const dash = fraction * circumference;
    return {
      index,
      value,
      fraction: round(fraction, 4),
      startAngle: round(start * 360, 2),
      endAngle: round(cumulative * 360, 2),
      dashArray: `${round(dash, 3)} ${round(Math.max(circumference - dash, 0), 3)}`,
      dashOffset: round(-start * circumference, 3),
    };
  });
}

/** Class name for the Nth series colour, cycling through four tokens. */
export function seriesClass(index: number): string {
  const slot = Number.isFinite(index) ? (Math.trunc(index) % 4 + 4) % 4 : 0;
  return `alan-series-${slot + 1}`;
}
