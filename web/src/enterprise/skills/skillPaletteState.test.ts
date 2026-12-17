import { describe, expect, it } from "vitest";

import {
  clampPaletteHighlight,
  isSkillPaletteTrigger,
  movePaletteHighlight,
  skillInvokeCommand,
} from "./skillPaletteState";

describe("skill picker helpers", () => {
  it("opens the picker only for the skill list commands", () => {
    expect(isSkillPaletteTrigger("/skills")).toBe(true);
    expect(isSkillPaletteTrigger("  /SKILLS  ")).toBe(true);
    expect(isSkillPaletteTrigger("/skills list")).toBe(true);
    expect(isSkillPaletteTrigger("/skill")).toBe(true);
    expect(isSkillPaletteTrigger("/skill attendance.daily_brief today")).toBe(false);
    expect(isSkillPaletteTrigger("/skills activate attendance.daily_brief")).toBe(false);
    expect(isSkillPaletteTrigger("attendance this week")).toBe(false);
  });

  it("turns a selected skill into the slash command for the composer", () => {
    expect(skillInvokeCommand({ skill_id: "attendance.daily_brief" })).toBe(
      "/skill attendance.daily_brief ",
    );
  });

  it("moves and clamps the highlighted row", () => {
    expect(movePaletteHighlight(0, 1, 3)).toBe(1);
    expect(movePaletteHighlight(2, 1, 3)).toBe(0);
    expect(movePaletteHighlight(0, -1, 3)).toBe(2);
    expect(movePaletteHighlight(0, 1, 0)).toBe(0);
    expect(clampPaletteHighlight(5, 3)).toBe(2);
    expect(clampPaletteHighlight(-1, 3)).toBe(0);
    expect(clampPaletteHighlight(0, 0)).toBe(0);
  });
});
