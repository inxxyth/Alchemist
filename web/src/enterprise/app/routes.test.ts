import { describe, expect, it } from "vitest";

import { DEFAULT_ENTERPRISE_FLAGS, ENTERPRISE_FEATURE_FLAGS } from "../features";
import {
  ENTERPRISE_SURFACES,
  SURFACES,
  firstVisibleSurface,
  isSurfaceEnabled,
  matchSurface,
  normalizeRoutePath,
  readRoutePath,
  resolveRoute,
  surfaceDescription,
  surfaceLabel,
  visibleSurfaces,
} from "./routes";

describe("enterprise app routes and surfaces", () => {
  it("defines the seven Phase 5 surfaces with flags where required", () => {
    expect(SURFACES).toHaveLength(7);
    expect(ENTERPRISE_SURFACES).toBe(SURFACES);
    expect(SURFACES.map((surface) => surface.id)).toEqual([
      "today",
      "ask-work",
      "investigate",
      "work-queue",
      "library",
      "graph-memory",
      "connect-admin",
    ]);
    expect(SURFACES.map((surface) => surface.path)).toEqual([
      "/today",
      "/ask-work",
      "/investigate",
      "/work-queue",
      "/library",
      "/graph-memory",
      "/connect-admin",
    ]);
    expect(matchSurface("/today")?.requiredFlag).toBe(
      ENTERPRISE_FEATURE_FLAGS.today,
    );
    expect(matchSurface("/ask-work")?.requiredFlag).toBe(
      ENTERPRISE_FEATURE_FLAGS.askWork,
    );
    expect(matchSurface("/investigate")?.requiredFlag).toBe(
      ENTERPRISE_FEATURE_FLAGS.investigationCanvas,
    );
    expect(matchSurface("/library")?.requiredFlag).toBe(
      ENTERPRISE_FEATURE_FLAGS.skills,
    );
    expect(matchSurface("/work-queue")?.requiredFlag).toBeUndefined();
    expect(matchSurface("/graph-memory")?.requiredFlag).toBeUndefined();
    expect(matchSurface("/connect-admin")?.requiredFlag).toBeUndefined();

    for (const surface of SURFACES) {
      expect(surface.label.en.trim().length).toBeGreaterThan(0);
      expect(surface.label.ar.trim().length).toBeGreaterThan(0);
      expect(surface.description.en.trim().length).toBeGreaterThan(0);
      expect(surface.description.ar.trim().length).toBeGreaterThan(0);
      expect(surfaceLabel(surface, "en")).toBe(surface.label.en);
      expect(surfaceLabel(surface, "ar")).toBe(surface.label.ar);
      expect(surfaceDescription(surface, "ar")).toBe(surface.description.ar);
    }
  });

  it("hides flagged surfaces by default and shows them when flags are true", () => {
    const defaults = visibleSurfaces(DEFAULT_ENTERPRISE_FLAGS);
    expect(defaults.map((surface) => surface.id)).toEqual([
      "work-queue",
      "graph-memory",
      "connect-admin",
    ]);

    const allOn = visibleSurfaces({
      "enterprise.today.v1": true,
      "enterprise.ask_work.v1": true,
      "enterprise.investigation_canvas.v1": true,
      "enterprise.skills.v1": true,
    });
    expect(allOn.map((surface) => surface.id)).toEqual(SURFACES.map((s) => s.id));

    const todayOnly = visibleSurfaces({ "enterprise.today.v1": true });
    expect(todayOnly.map((surface) => surface.id)).toEqual([
      "today",
      "work-queue",
      "graph-memory",
      "connect-admin",
    ]);
    expect(visibleSurfaces({ "enterprise.today.v1": false }).map((s) => s.id)).not.toContain(
      "today",
    );
    expect(visibleSurfaces(undefined).map((s) => s.id)).toEqual([
      "work-queue",
      "graph-memory",
      "connect-admin",
    ]);

    const today = matchSurface("/today");
    expect(today).toBeDefined();
    if (today) {
      expect(isSurfaceEnabled(today, {})).toBe(false);
      expect(isSurfaceEnabled(today, { "enterprise.today.v1": true })).toBe(true);
    }
  });

  it("returns honest plain-language unavailable states for hidden and unwired routes", () => {
    const hidden = resolveRoute("/library", {});
    expect(hidden.kind).toBe("unavailable");
    if (hidden.kind === "unavailable") {
      expect(hidden.surface.id).toBe("library");
      expect(hidden.reason).toBe("flag-disabled");
    }

    const enabledButUnwired = resolveRoute("/library", { "enterprise.skills.v1": true });
    expect(enabledButUnwired.kind).toBe("unavailable");
    if (enabledButUnwired.kind === "unavailable") {
      expect(enabledButUnwired.surface.id).toBe("library");
      expect(enabledButUnwired.reason).toBe("not-connected");
    }

    // Unflagged surfaces are visible in nav but their backend route is not wired yet.
    const workQueue = resolveRoute("/work-queue", {});
    expect(workQueue.kind).toBe("unavailable");
    if (workQueue.kind === "unavailable") {
      expect(workQueue.surface.id).toBe("work-queue");
      expect(workQueue.reason).toBe("not-connected");
    }

    const unknown = resolveRoute("/does-not-exist", {});
    expect(unknown).toEqual({ kind: "not-found", path: "/does-not-exist" });
  });

  it("resolves root to the first visible surface and supports hash/path parsing", () => {
    const defaultRoot = resolveRoute("/", {});
    expect(defaultRoot.kind).toBe("unavailable");
    if (defaultRoot.kind === "unavailable") {
      expect(defaultRoot.surface.id).toBe("work-queue");
      expect(defaultRoot.reason).toBe("not-connected");
    }
    expect(firstVisibleSurface({ "enterprise.today.v1": true })?.id).toBe("today");

    expect(normalizeRoutePath("")).toBe("/");
    expect(normalizeRoutePath("/enterprise-app.html")).toBe("/");
    expect(normalizeRoutePath("/today/?x=1#frag")).toBe("/today");
    expect(normalizeRoutePath("today")).toBe("/today");
    expect(readRoutePath("#/library", "/enterprise-app.html")).toBe("/library");
    expect(readRoutePath("", "/today")).toBe("/today");
    expect(readRoutePath("", "/enterprise-app.html")).toBe("/");
  });
});
