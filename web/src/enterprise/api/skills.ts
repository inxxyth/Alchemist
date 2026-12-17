import { enterpriseRequest } from "./client";
import type { AskResponse, SkillCommandPayload } from "../types";

export function fetchSkills(): Promise<SkillCommandPayload> {
  return enterpriseRequest<SkillCommandPayload>("/skills");
}

export function runSkillCommand(command: string): Promise<SkillCommandPayload> {
  return enterpriseRequest<AskResponse>("/ask", {
    method: "POST",
    body: JSON.stringify({ question: command, history: [] }),
  }).then((response) => {
    if (response.skill_command) return response.skill_command;
    throw new Error(response.message || "The skill command did not return a result.");
  });
}
