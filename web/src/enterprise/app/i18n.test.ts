import { describe, expect, it } from "vitest";

import {
  appT,
  direction,
  greetingLabel,
  hasMessage,
  isMachineCodeHeadline,
  isRtl,
  noticeMessage,
  pickText,
  resolveLocale,
  roleLabel,
} from "./i18n";

describe("enterprise app i18n and RTL", () => {
  it("resolves English and Arabic with rtl direction", () => {
    expect(resolveLocale("en")).toBe("en");
    expect(resolveLocale("ar-AE")).toBe("ar");
    expect(resolveLocale("ar_AE")).toBe("ar");
    expect(resolveLocale("fr")).toBe("en");
    expect(direction("ar")).toBe("rtl");
    expect(direction("en")).toBe("ltr");
    expect(isRtl("ar-AE")).toBe(true);
    expect(isRtl("en")).toBe(false);
  });

  it("provides plain-language app messages in both locales", () => {
    const keys = [
      "skipLink",
      "brandSub",
      "navLabel",
      "loadingTitle",
      "errorTitle",
      "expiredTitle",
      "anonymousTitle",
      "flagDisabledTitle",
      "flagDisabledBody",
      "notConnectedTitle",
      "notConnectedBody",
      "notConnectedNext",
      "notFoundTitle",
      "signedOutNotice",
      "errorBoundaryTitle",
    ];
    for (const key of keys) {
      expect(hasMessage(key)).toBe(true);
      const en = appT(key, "en");
      const ar = appT(key, "ar");
      expect(en.trim().length).toBeGreaterThan(0);
      expect(ar.trim().length).toBeGreaterThan(0);
      expect(en).not.toBe(key);
      expect(ar).not.toBe(key);
      expect(isMachineCodeHeadline(en)).toBe(false);
      expect(isMachineCodeHeadline(ar)).toBe(false);
      expect(en).not.toContain("NO_EVIDENCE");
      expect(ar).not.toContain("NO_EVIDENCE");
    }
  });

  it("picks localized text and notices", () => {
    const pair = { en: "Today", ar: "اليوم" };
    expect(pickText(pair, "en")).toBe("Today");
    expect(pickText(pair, "ar")).toBe("اليوم");
    expect(pickText(pair, "ar-AE")).toBe("اليوم");
    expect(noticeMessage("signed_out", "en")).toBe(appT("signedOutNotice", "en"));
    expect(noticeMessage("signed_in", "ar")).toBe(appT("signedInNotice", "ar"));
    expect(noticeMessage("session_verified", "en")).toBe(appT("verifiedNotice", "en"));
    expect(noticeMessage(null, "en")).toBeNull();
    expect(noticeMessage("something_else", "en")).toBeNull();
  });

  it("builds role-aware plain-language greetings", () => {
    expect(greetingLabel(null, "en")).toBe(appT("greetingAnonymous", "en"));
    expect(greetingLabel(null, "ar", "expired")).toBe(appT("greetingExpired", "ar"));
    expect(greetingLabel({ roles: ["principal"] }, "en")).toBe("Welcome, Principal");
    expect(greetingLabel({ roles: ["attendance_officer"] }, "en")).toContain(
      "Attendance Officer",
    );
    const arabicGreeting = greetingLabel({ roles: ["principal"] }, "ar");
    expect(arabicGreeting).toContain("مرحباً");
    expect(arabicGreeting).toContain("المدير");
    expect(roleLabel("nurse", "ar")).toBe("ممرضة المدرسة");
    expect(roleLabel(null, "en")).toBe("Staff member");
    expect(roleLabel("unknown_role", "en")).toBe("Unknown Role");
    expect(isMachineCodeHeadline(greetingLabel({ roles: ["principal"] }, "en"))).toBe(false);
  });
});
