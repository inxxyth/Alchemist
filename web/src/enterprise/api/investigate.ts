import { enterpriseRequest } from "./client";
import type {
  InvestigationOverride,
  PlannerCatalog,
  UniversalAnswer,
} from "../types";

export function fetchPlannerCatalog(): Promise<PlannerCatalog> {
  return enterpriseRequest<PlannerCatalog>("/catalog");
}

export function runUniversalInvestigation(
  question: string,
  overrides: InvestigationOverride = {},
): Promise<UniversalAnswer> {
  return enterpriseRequest<UniversalAnswer>("/investigate", {
    method: "POST",
    body: JSON.stringify({ question, overrides }),
  });
}
