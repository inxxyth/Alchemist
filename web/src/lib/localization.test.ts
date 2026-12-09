// ALAN-1 Day 13 — localization, clause captions and RTL geometry.
//
// Pure node-env tests: no React, no DOM.  They pin the contract the components
// rely on: English is the default, every English key has an Arabic value, the
// locale→dir mapping is total, a missing Arabic clause title is an explicit
// marker (never a translation), and RTL chart geometry mirrors.

import { describe, expect, it } from "vitest";
import {
  branding,
  dirFor,
  messageKeys,
  translate,
  translations,
} from "./branding";
import {
  clauseArabicLabel,
  clauseCaption,
  clauseEnglishLabel,
} from "./clause";
import { artifactCountLabel, artifactSafetyText, type ArtifactSummary } from "./artifact";
import { pillLabel } from "./chat";
import { healthSectionText } from "./welfare";
import { templateKindLabel, templateSourceText } from "./template";
import { barLayout, sparklinePoints } from "./plugin";

const ARABIC = /[\u0600-\u06FF]/;

describe("locale and message catalogue", () => {
  it("defaults to English and offers exactly English and Arabic", () => {
    expect(branding.defaultLocale).toBe("en");
    expect(branding.locales).toEqual(["en", "ar"]);
    expect(dirFor("en")).toBe("ltr");
    expect(dirFor("ar")).toBe("rtl");
  });

  it("has an Arabic value for every English key and no extras", () => {
    const enKeys = Object.keys(translations.en).sort();
    const arKeys = Object.keys(translations.ar).sort();
    expect(arKeys).toEqual(enKeys);
    expect(messageKeys()).toHaveLength(enKeys.length);
    for (const key of messageKeys()) {
      expect(translate("en", key).trim().length, `en:${key}`).toBeGreaterThan(0);
      expect(translate("ar", key).trim().length, `ar:${key}`).toBeGreaterThan(0);
    }
  });

  it("keeps core Arabic labels in Arabic script", () => {
    for (const key of [
      "greeting",
      "tabOverview",
      "tabAlan",
      "tabWorkbench",
      "clauseArabicMissing",
      "noEvidenceTitle",
      "send",
      "welfareTitle",
      "templateShipped",
      "artifactNoCount",
    ] as const) {
      expect(translate("ar", key), key).toMatch(ARABIC);
    }
  });

  it("interpolates without leaving placeholders behind", () => {
    expect(translate("en", "waiting", { count: 3 })).toBe("3 waiting");
    expect(translate("ar", "waiting", { count: 3 })).toContain("3");
    expect(translate("en", "packLabel", { pack: "abc" })).toBe("pack abc");
    expect(translate("ar", "packLabel", { pack: "abc" })).toContain("abc");
  });
});

describe("bilingual clause captions", () => {
  it("shows the English caption and an explicit marker when Arabic is absent", () => {
    const caption = clauseCaption({
      title: "Attendance policy",
      heading: "Staged warning",
    });
    expect(caption.english).toBe("Staged warning");
    expect(caption.arabic).toBeNull();
    expect(caption.missing).toBe(true);
    expect(clauseArabicLabel("en")).toBe("Arabic title not in pack");
    expect(clauseArabicLabel("ar")).toMatch(ARABIC);
  });

  it("renders both captions when the pack supplies an Arabic title", () => {
    const caption = clauseCaption({
      title: "Attendance policy",
      heading: "Staged warning",
      heading_ar: "إنذار مرحلي",
    });
    expect(caption.english).toBe("Staged warning");
    expect(caption.arabic).toBe("إنذار مرحلي");
    expect(caption.missing).toBe(false);
  });

  it("never invents an Arabic caption from an English title", () => {
    const caption = clauseCaption({ title: "Chronic absence" });
    expect(caption.arabic).toBeNull();
    expect(clauseEnglishLabel("en")).toBe("English title not recorded");
  });
});

describe("localized evidence and helper copy", () => {
  it("localizes pill labels without exposing the refusal code", () => {
    expect(pillLabel({ kind: "policy", clause_number: "4" }, "en")).toBe(
      "Clause 4",
    );
    expect(pillLabel({ kind: "policy", clause_number: "4" }, "ar")).toContain(
      "4",
    );
    expect(pillLabel({ kind: "policy", clause_number: "4" }, "ar")).toMatch(
      ARABIC,
    );
    const refusal = pillLabel({ kind: "refusal", code: "NO_EVIDENCE" }, "ar");
    expect(refusal).toMatch(ARABIC);
    expect(refusal).not.toContain("NO_EVIDENCE");
    expect(
      pillLabel({ kind: "refusal", code: "NO_EVIDENCE" }, "en"),
    ).toBe("Couldn't confirm");
  });

  it("localizes artifact counts and template names without changing the data", () => {
    const artifact = {
      slides: 12,
      sheets: 0,
      pages: 0,
      headings: [],
    } as unknown as ArtifactSummary;
    expect(artifactCountLabel(artifact, "en")).toBe("12 slides");
    expect(artifactCountLabel(artifact, "ar")).toContain("12");
    expect(artifactSafetyText({ has_macros: false, has_external_links: false } as ArtifactSummary, "ar")).toMatch(ARABIC);
    expect(templateKindLabel("DOCX", "en")).toBe("DOCX document");
    expect(templateKindLabel("DOCX", "ar")).toMatch(ARABIC);
    expect(templateSourceText(null, "en")).toBe("Shipped template");
    expect(templateSourceText(null, "ar")).toMatch(ARABIC);
    expect(healthSectionText({ grade_level: 9, active: 28, present: 0, marked: 0, completeness_pct: 0, status: "OK" }, "ar")).toContain("9");
  });
});

describe("RTL chart geometry", () => {
  it("mirrors a sparkline across the inline axis", () => {
    expect(sparklinePoints([0, 1, 2, 3], 90, 30, true).map((point) => point.x)).toEqual([
      90, 60, 30, 0,
    ]);
  });

  it("draws RTL bars from the inline-start (right) edge", () => {
    const bars = barLayout([1, 2], 102, 10, 2, true);
    expect(bars.map((bar) => bar.x)).toEqual([52, 0]);
    expect(bars.map((bar) => bar.width)).toEqual([50, 50]);
  });
});
