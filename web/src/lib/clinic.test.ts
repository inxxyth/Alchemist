import { describe, expect, it } from "vitest";
import { ApiError } from "../api/client";
import {
  clinicApprovalHref,
  clinicErrorCode,
  completenessLabel,
  episodeStatusTone,
  patternTone,
} from "./clinic";

describe("clinic helpers", () => {
  it("tones the episode status", () => {
    expect(episodeStatusTone("CLOSED")).toBe("good");
    expect(episodeStatusTone("INCOMPLETE")).toBe("critical");
    expect(episodeStatusTone("AWAITING_NOTIFICATION")).toBe("warning");
    expect(episodeStatusTone("OPEN")).toBe("neutral");
  });

  it("tones patterns by severity", () => {
    expect(patternTone("critical")).toBe("critical");
    expect(patternTone("warning")).toBe("warning");
    expect(patternTone("info")).toBe("neutral");
  });

  it("labels completeness codes", () => {
    expect(completenessLabel("OUTCOME_RECORDED")).toBe("Outcome recorded");
    expect(completenessLabel("CUSTOM_CODE")).toBe("CUSTOM_CODE");
  });

  it("extracts the refusal code from FastAPI's nested detail", () => {
    const error = new ApiError(409, {
      detail: { code: "CLINIC_MEDICATION_REFUSED", refusal_code: "NO_CONSENT" },
    });
    expect(clinicErrorCode(error)).toBe("NO_CONSENT");
  });

  it("builds an approval link only for an id", () => {
    expect(clinicApprovalHref("ACT-00001")).toBe("/approvals#ACT-00001");
    expect(clinicApprovalHref(null)).toBeNull();
  });
});
