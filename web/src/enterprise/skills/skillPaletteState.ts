import type { SkillSummary } from "../types";

export const SKILL_PALETTE_TRIGGERS = ["/skills", "/skills list", "/skill"];

export function isSkillPaletteTrigger(value: string): boolean {
  return SKILL_PALETTE_TRIGGERS.includes(value.trim().toLowerCase());
}

export function skillInvokeCommand(skill: Pick<SkillSummary, "skill_id">): string {
  return `/skill ${skill.skill_id} `;
}

export function movePaletteHighlight(
  current: number,
  delta: number,
  count: number,
): number {
  if (count <= 0) return 0;
  const base = current < 0 ? 0 : current;
  return (base + delta + count) % count;
}

export function clampPaletteHighlight(index: number, count: number): number {
  if (count <= 0) return 0;
  return Math.max(0, Math.min(index, count - 1));
}
