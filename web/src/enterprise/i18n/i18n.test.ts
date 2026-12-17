import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { BilingualNotice } from "./BilingualNotice";
import {
  direction,
  fitText,
  formatDateGST,
  formatPolicyCitation,
  isMachineCodeHeadline,
  isRtl,
  refusalHeadline,
  renderParentTemplate,
  resolveLocale,
  t,
} from "./i18n";

describe("AR/EN i18n and RTL UI QA", () => {
  it("defaults to English unless the school locale is Arabic", () => {
    expect(resolveLocale(undefined)).toBe("en");
    expect(resolveLocale("en-AE")).toBe("en");
    expect(resolveLocale("fr")).toBe("en");
    expect(resolveLocale("ar")).toBe("ar");
    expect(resolveLocale("ar_AE")).toBe("ar");
    expect(direction("ar")).toBe("rtl");
    expect(direction("en")).toBe("ltr");
    expect(isRtl("ar")).toBe(true);
    expect(isRtl("en")).toBe(false);
    expect(t("common.approve", "ar")).toBe("موافقة");
    expect(t("common.today", "en")).toBe("Today");
    expect(t("common.approve", "ar")).toMatch(/[\u0600-\u06FF]/);
    expect(t("common.empty", "ar")).toBe("لا يوجد ما يحتاج إلى انتباهك الآن.");
  });

  it("renders Arabic refusal headlines without bare machine codes", () => {
    for (const code of [
      "STALE_DATA",
      "NO_EVIDENCE",
      "GATE_BLOCKED",
      "TENANT_DENIED",
      "PLANNER_UNAVAILABLE",
    ]) {
      const ar = refusalHeadline(code, "ar");
      expect(ar).toMatch(/[\u0600-\u06FF]/);
      expect(ar).not.toContain(code);
      expect(ar).not.toBe(refusalHeadline(code, "en"));
      expect(isMachineCodeHeadline(ar)).toBe(false);
      expect(isMachineCodeHeadline(refusalHeadline(code, "en"))).toBe(false);
    }
    expect(isMachineCodeHeadline("STALE_DATA")).toBe(true);
    const html = renderToStaticMarkup(
      createElement(BilingualNotice, {
        locale: "ar",
        titleEn: "Attendance notice",
        titleAr: "إشعار الحضور",
        refusal: {
          code: "STALE_DATA",
          missing: ["مزامنة الحضور الحديثة"],
          nextSteps: ["تحديث المزامنة ثم المحاولة مرة أخرى"],
        },
      }),
    );
    expect(html).toContain('dir="rtl"');
    expect(html).toContain('lang="ar"');
    expect(html).toContain("إشعار الحضور");
    expect(html).toContain('data-refusal-code="STALE_DATA"');
    expect(html).not.toContain(">STALE_DATA<");
    expect(html).toContain("المطلوب");
    expect(html).toContain("مزامنة الحضور الحديثة");
    expect(html).toContain("ما يمكنك تجربته");
  });

  it("formats policy citations, dates in GST and RTL-safe truncation", () => {
    const citation = {
      source: "synthetic-moe",
      revision: "2026.1",
      effective_date: "2026-09-01",
      document_id: "policy-syn-attendance",
      clause_id: "clause-1",
      snapshot_id: "snap-syn-001",
    };
    const en = formatPolicyCitation(citation, "en");
    expect(en).toContain("Source: synthetic-moe");
    expect(en).toContain("Revision: 2026.1");
    expect(en).toContain("Effective: 2026-09-01");
    expect(en).toContain("Clause: clause-1");
    const ar = formatPolicyCitation(citation, "ar");
    expect(ar).toContain("المصدر: synthetic-moe");
    expect(ar).toContain("المراجعة: 2026.1");
    expect(ar).toContain("تاريخ السريان: 2026-09-01");
    expect(ar).toContain("البند: clause-1");
    expect(ar).not.toBe(en);
    // 14:00 UTC+04 is 10:00 UTC; date/time formatting respects Asia/Dubai.
    expect(formatDateGST("2026-12-10T14:00:00+04:00", "en")).toBe(
      "10 Dec 2026, 14:00 GST (UTC+04:00)",
    );
    const dateAr = formatDateGST("2026-12-10T14:00:00+04:00", "ar");
    expect(dateAr).toContain("ديسمبر");
    expect(dateAr).toContain("بتوقيت الخليج");
    expect(dateAr).toContain("UTC+04:00");
    const longEn = "A very long attendance heading that must be clipped";
    const clippedEn = fitText(longEn, 20, "en");
    expect(clippedEn.length).toBeLessThanOrEqual(20);
    expect(clippedEn.endsWith("…")).toBe(true);
    const longAr = "عنوان طويل جدًا يحتاج إلى اختصار حتى لا يفيض في الواجهة";
    const clippedAr = fitText(longAr, 18, "ar");
    expect([...clippedAr].length).toBeLessThanOrEqual(18);
    expect(clippedAr.startsWith("…")).toBe(true);
  });

  it("renders Arabic parent templates and bilingual notice metadata", () => {
    const ar = renderParentTemplate("attendance_notice", "ar", {
      school_name: "مدرسة تجريبية",
      family_label: "ولي الأمر",
      details: "يرجى مراجعة الحضور.",
    });
    expect(ar.locale).toBe("ar");
    expect(ar.direction).toBe("rtl");
    expect(ar.subject).toContain("إشعار حضور");
    expect(ar.body).toContain("ولي الأمر");
    expect(ar.body).not.toContain("attendance_notice");
    const html = renderToStaticMarkup(
      createElement(BilingualNotice, {
        locale: "en",
        titleEn: "Attendance notice",
        titleAr: "إشعار الحضور",
        bodyEn: "Body text",
        citation: {
          source: "synthetic-moe",
          revision: "2026.1",
          effective_date: "2026-09-01",
        },
        dateIso: "2026-12-10T14:00:00+04:00",
      }),
    );
    expect(html).toContain('dir="ltr"');
    expect(html).toContain('lang="en"');
    expect(html).toContain("Attendance notice");
    expect(html).toContain("Source: synthetic-moe");
    expect(html).toContain("GST (UTC+04:00)");
    expect(html).not.toContain("attendance_notice");
  });
});
