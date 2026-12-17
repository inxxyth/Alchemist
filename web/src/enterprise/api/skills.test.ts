import { afterEach, describe, expect, it, vi } from "vitest";

import { fetchSkills, runSkillCommand } from "./skills";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("skills API", () => {
  it("loads the live registry from the enterprise namespace", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        kind: "skill_list",
        command: "/skills",
        message: "You have 0 skills.",
        mode: "ask",
        skills: [],
      }),
    });
    vi.stubGlobal("fetch", fetchMock);
    const result = await fetchSkills();
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/enterprise/v1/skills",
      expect.objectContaining({ credentials: "include" }),
    );
    expect(result.kind).toBe("skill_list");
  });

  it("runs slash commands through Ask and returns the skill command payload", async () => {
    const skillCommand = {
      kind: "skill_activated",
      command: "/skill activate attendance.daily_brief",
      message: "Daily attendance brief and ladder is now active.",
      mode: "ask",
      skills: [],
    };
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        status: "answer",
        question: "/skill activate attendance.daily_brief",
        answer: skillCommand.message,
        message: skillCommand.message,
        results: [],
        skill_command: skillCommand,
      }),
    });
    vi.stubGlobal("fetch", fetchMock);
    const result = await runSkillCommand("/skill activate attendance.daily_brief");
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/enterprise/v1/ask",
      expect.objectContaining({ method: "POST" }),
    );
    expect(result.kind).toBe("skill_activated");
  });

  it("surfaces plain API errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 400,
        json: async () => ({ message: "Invalid request." }),
      }),
    );
    await expect(runSkillCommand("/skills")).rejects.toThrow("Invalid request.");
  });
});
