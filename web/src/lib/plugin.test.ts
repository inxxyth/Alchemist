import { describe, expect, it } from "vitest";
import {
  ALAN_COMPOSER_SEAM,
  ALAN_GREETING,
  ALAN_GUARDRAIL,
  ALAN_NOTHING_STAGED,
  ALAN_TILES,
  ALAN_VOICE_SEAM,
  CHAT_TABS,
  DEFAULT_TAB,
  MIC_LABELS,
  MIC_STATES,
  PLUGIN_TABS,
  WORKBENCH_LINKS,
  barLayout,
  donutSegments,
  micStatusText,
  nextMicState,
  seriesClass,
  sparklinePath,
  sparklinePoints,
  tabsFor,
} from "./plugin";

const hasNaN = (value: string) => /NaN|Infinity|undefined|null|-0(?!\d)/.test(value);

describe("sparkline geometry", () => {
  it("returns nothing for an empty series", () => {
    expect(sparklinePoints([], 120, 40)).toEqual([]);
    expect(sparklinePath([], 120, 40)).toBe("");
  });

  it("draws a single value at mid-height", () => {
    expect(sparklinePoints([7], 120, 40)).toEqual([{ x: 60, y: 20 }]);
    expect(sparklinePath([7], 120, 40)).toBe("M 60 20");
  });

  it("flips y so a rising series rises on screen", () => {
    const points = sparklinePoints([0, 1, 2, 3], 90, 30);
    expect(points).toHaveLength(4);
    const ys = points.map((point) => point.y);
    expect(ys).toEqual([...ys].sort((a, b) => b - a));
    expect(ys[0]).toBe(30);
    expect(ys[3]).toBe(0);
    expect(points.map((point) => point.x)).toEqual([0, 30, 60, 90]);
  });

  it("centres a flat series and drops non-finite readings", () => {
    expect(sparklinePoints([4, 4, 4], 100, 50).map((point) => point.y)).toEqual([25, 25, 25]);
    expect(sparklinePoints([1, Number.NaN, 3], 100, 50)).toHaveLength(2);
    // A zero-sized box is clamped to 1×1 rather than producing NaN coordinates.
    expect(sparklinePoints([1, 2], 0, 0)).toEqual([{ x: 0, y: 1 }, { x: 1, y: 0 }]);
  });

  it("never emits NaN into a path", () => {
    const path = sparklinePath([Number.NaN, Number.POSITIVE_INFINITY], 80, 20);
    expect(path).not.toMatch(/NaN|Infinity/);
    expect(hasNaN(sparklinePath([0, 10], 80, 20))).toBe(false);
  });
});

describe("bar layout", () => {
  it("returns nothing for an empty series", () => {
    expect(barLayout([], 200, 80, 4)).toEqual([]);
  });

  it("gives a single bar the full track", () => {
    const [bar] = barLayout([5], 200, 80, 4);
    expect(bar.width).toBe(200);
    expect(bar.height).toBe(80);
    expect(bar.y).toBe(0);
    expect(bar.x).toBe(0);
  });

  it("scales monotonically and respects the gap", () => {
    const bars = barLayout([1, 2, 4], 300, 60, 10);
    expect(bars).toHaveLength(3);
    expect(bars.map((bar) => bar.height)).toEqual([15, 30, 60]);
    expect(bars.map((bar) => bar.x)).toEqual([0, 103.33, 206.67]);
    const lastX = bars[2].x + bars[2].width;
    expect(lastX).toBeLessThanOrEqual(300);
  });

  it("keeps a row for a non-finite value with zero height", () => {
    const bars = barLayout([Number.NaN, 4], 100, 40, 0);
    expect(bars).toHaveLength(2);
    expect(bars[0].value).toBe(0);
    expect(bars[0].height).toBe(0);
    expect(bars[1].height).toBe(40);
    expect(hasNaN(bars.map((bar) => `${bar.x}${bar.y}${bar.width}${bar.height}`).join(" "))).toBe(
      false,
    );
  });

  it("does not divide by zero for an all-zero series", () => {
    const bars = barLayout([0, 0], 100, 40, 0);
    expect(bars.every((bar) => bar.height === 0 && !Number.isNaN(bar.y))).toBe(true);
  });
});

describe("donut geometry", () => {
  it("returns nothing for empty or zero totals", () => {
    expect(donutSegments([], 40)).toEqual([]);
    expect(donutSegments([0, 0], 40)).toEqual([]);
  });

  it("gives a single value the whole ring", () => {
    const segments = donutSegments([3], 10);
    expect(segments).toHaveLength(1);
    expect(segments[0].fraction).toBe(1);
    expect(segments[0].startAngle).toBe(0);
    expect(segments[0].endAngle).toBe(360);
    expect(segments[0].dashOffset).toBe(0);
  });

  it("produces contiguous segments that sum to one revolution", () => {
    const segments = donutSegments([1, 1, 2], 50);
    expect(segments).toHaveLength(3);
    expect(segments[0].startAngle).toBe(0);
    expect(segments[0].endAngle).toBe(segments[1].startAngle);
    expect(segments[1].endAngle).toBe(segments[2].startAngle);
    expect(segments[2].endAngle).toBe(360);
    const total = segments.reduce((sum, segment) => sum + segment.fraction, 0);
    expect(total).toBeCloseTo(1, 3);
  });

  it("treats negatives and non-finite values as zero without NaN", () => {
    const segments = donutSegments([-4, Number.NaN, 8], 20);
    expect(segments).toHaveLength(3);
    expect(segments[0].fraction).toBe(0);
    expect(segments[1].fraction).toBe(0);
    expect(segments[2].fraction).toBe(1);
    const text = segments.map((segment) => segment.dashArray).join(" ");
    expect(hasNaN(text)).toBe(false);
    expect(donutSegments([1], 0)).toEqual([]);
  });

  it("cycles series classes safely", () => {
    expect(seriesClass(0)).toBe("alan-series-1");
    expect(seriesClass(4)).toBe("alan-series-1");
    expect(seriesClass(-1)).toBe("alan-series-4");
    expect(seriesClass(Number.NaN)).toBe("alan-series-1");
  });
});

describe("plugin tabs", () => {
  it("defaults to Overview first", () => {
    expect(DEFAULT_TAB).toBe("overview");
    expect(PLUGIN_TABS[0].id).toBe("overview");
    expect(PLUGIN_TABS.map((tab) => tab.label)).toEqual(["Overview", "Veylora", "Workbench"]);
  });

  it("drops Workbench from the standalone chat surface", () => {
    expect(CHAT_TABS.map((tab) => tab.id)).toEqual(["overview", "alan"]);
    expect(tabsFor("chat")).toBe(CHAT_TABS);
    expect(tabsFor("plugin")).toBe(PLUGIN_TABS);
  });
});

describe("plugin copy", () => {
  it("uses the exact greeting from the plan", () => {
    expect(ALAN_GREETING).toBe("Good morning. Here is what needs you today.");
  });

  it("states the guardrail in one line", () => {
    expect(ALAN_GUARDRAIL).toContain("reads, explains, renders and proposes");
    expect(ALAN_GUARDRAIL).toContain("nothing is sent without human approval");
  });

  it("keeps an explicit empty staged sentence for a real zero", () => {
    expect(ALAN_NOTHING_STAGED).toBe("Nothing is staged yet.");
  });

  it("names the four overview tiles and their evidence sources", () => {
    expect(ALAN_TILES.map((tile) => tile.label)).toEqual([
      "Work today",
      "Needs you",
      "Files",
      "Hours returned",
    ]);
    expect(ALAN_TILES[0].detail).toContain("agent runs");
    expect(ALAN_TILES[3].detail).toContain("ROI");
  });

  it("keeps the voice and composer seams explicit", () => {
    expect(ALAN_VOICE_SEAM).toContain("voice cannot approve anything");
    expect(ALAN_COMPOSER_SEAM).toContain("Nothing is sent");
  });
});

describe("workbench links", () => {
  it("points at existing, unique routes", () => {
    const routes = WORKBENCH_LINKS.map((link) => link.to);
    expect(new Set(routes).size).toBe(routes.length);
    expect(routes.every((route) => route.startsWith("/"))).toBe(true);
    expect(routes[0]).toBe("/");
    expect(routes).toContain("/approvals");
    expect(routes).not.toContain("/agent");
    expect(routes).not.toContain("/executive");
    expect(routes).not.toContain("/sinker");
  });
});

describe("mic state machine", () => {
  it("cycles Idle → Listening → Thinking → Speaking → Muted → Idle", () => {
    expect(MIC_STATES).toEqual(["idle", "listening", "thinking", "speaking", "muted"]);
    expect(nextMicState("idle")).toBe("listening");
    expect(nextMicState("listening")).toBe("thinking");
    expect(nextMicState("thinking")).toBe("speaking");
    expect(nextMicState("speaking")).toBe("muted");
    expect(nextMicState("muted")).toBe("idle");
  });

  it("labels each state for the aria-live status line", () => {
    for (const state of MIC_STATES) {
      expect(micStatusText(state)).toContain(MIC_LABELS[state]);
      expect(micStatusText(state)).toContain("No audio is captured");
    }
  });
});
