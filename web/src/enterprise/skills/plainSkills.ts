import { plainAutonomy } from "../plain";
import type { SkillCommandPayload, SkillSummary } from "../types";

const CHECK_LABELS: Record<string, string> = {
  only_read_propose_tools: "Only reads and suggests — never changes records on its own",
  requires_gate_approval: "A named person must approve every action",
  output_has_citations: "Every answer shows where the facts came from",
  permission_subset_owner: "Stays within the person's own access",
  no_secrets_pii: "No private details or passwords inside",
  injection_clean: "No hidden or sneaky instructions",
  dry_run_only: "Can be tried safely first",
};

const REFUSAL_LABELS: Record<string, string> = {
  ACL_DENIED: "Your role can't turn on this skill. Ask a school leader or IT admin.",
  TENANT_DENIED: "That skill belongs to a different school.",
  SKILL_INVALID: "This skill has not passed its safety checks yet, so it can't be turned on.",
  INSUFFICIENT_DATA: "I need a little more information to do that.",
};

export function plainSkillStatus(
  skill: Pick<SkillSummary, "active" | "status" | "ready_to_activate">,
): string {
  if (skill.active) return "On";
  if (skill.ready_to_activate) return "Ready to turn on";
  if (skill.status === "shadow") return "In training";
  if (skill.status === "deprecated") return "Retired";
  if (skill.status === "archived") return "Archived";
  return "Needs review";
}

export function plainSkillCheck(check: string): string {
  return CHECK_LABELS[check] ?? "A safety check";
}

export function plainSkillScanFinding(finding: string): string {
  if (finding === "pii_pattern_detected") {
    return "Personal or sensitive details were found inside";
  }
  if (finding.startsWith("secret_pattern")) {
    return "A password or secret key was found inside";
  }
  if (finding.startsWith("instruction_pattern")) {
    return "Hidden or untrusted instructions were found";
  }
  if (finding === "invisible_unicode") {
    return "Hidden characters were found";
  }
  return "A safety check did not pass";
}

export function plainSkillCanDo(
  skill: Pick<SkillSummary, "autonomy_ceiling">,
): string {
  return plainAutonomy(skill.autonomy_ceiling);
}

export function plainSkillRefusal(payload: SkillCommandPayload): string {
  const code = payload.refusal?.code ?? "";
  return (
    REFUSAL_LABELS[code] ??
    "I couldn't do that just now. Please check the skill and try again."
  );
}

export function plainSkillHeadline(payload: SkillCommandPayload): string {
  const name = payload.skill?.name;
  if (payload.refusal) {
    return plainSkillRefusal(payload);
  }
  if (payload.kind === "skill_activated") {
    return name
      ? `${name} is now on. Type /skills in Ask, Work or Investigate to use it.`
      : "The skill is now on.";
  }
  if (payload.kind === "skill_created") {
    return name
      ? `A new skill called ${name} was saved. It is not on yet — a person needs to check it first.`
      : "A new skill was saved. It is not on yet — a person needs to check it first.";
  }
  if (payload.kind === "skill_info") {
    return name
      ? `${name}: what it does and what has been checked.`
      : "Skill details and checks.";
  }
  if (payload.kind === "skill_invoked") {
    return name ? `Using ${name}.` : "Using the chosen skill.";
  }
  return "Choose a skill to turn on or use. A person turns it on after the checks pass, and every action still needs approval.";
}
