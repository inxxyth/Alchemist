import { useEffect, useState } from "react";

import { fetchSkills, runSkillCommand } from "../api/skills";
import { SkillCommandPanel } from "./SkillCommandPanel";
import type { SkillCommandPayload, SkillSummary } from "../types";

export function SkillLibrary({
  onUseSkill,
  onCreateSkill,
}: {
  onUseSkill?: (command: string, mode: "ask" | "work") => void;
  onCreateSkill?: () => void;
}) {
  const [payload, setPayload] = useState<SkillCommandPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = () => {
    setLoading(true);
    setError(null);
    fetchSkills()
      .then((data) => {
        setPayload(data);
        setLoading(false);
      })
      .catch(() => {
        setLoading(false);
        setError(
          "The live skill registry isn't connected right now. Make sure the preview service is running, then refresh.",
        );
      });
  };

  useEffect(() => {
    refresh();
  }, []);

  const handleCommand = (command: string) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    runSkillCommand(command)
      .then((result) =>
        fetchSkills().then((list) => {
          setPayload({
            ...list,
            kind: result.kind,
            command: result.command,
            message: result.message || list.message,
            mode: result.mode,
            skill: result.skill ?? null,
            validation: result.validation ?? null,
            refusal: result.refusal ?? null,
            invoked: false,
          });
        }),
      )
      .then(() => setBusy(false))
      .catch((err: unknown) => {
        setBusy(false);
        setError(
          err instanceof Error && err.message
            ? err.message
            : "Alan couldn't update skills just now. Please try again.",
        );
      });
  };

  const handleUse = (skill: SkillSummary, mode: "ask" | "work") => {
    onUseSkill?.(skill.invoke_command, mode);
  };

  return (
    <section className="enterprise-skill-library">
      <header className="ent-view-head ent-library-head">
        <div className="ent-view-head-main">
          <div className="ent-eyebrow">Skill Library</div>
          <h2>Skill Library</h2>
          <p>
            These are the live registered skills. Skills start as drafts. A named person runs the
            security tests and evals before anything becomes active or runs on a schedule.
          </p>
        </div>
        <button type="button" className="ent-primary-btn" onClick={onCreateSkill}>
          + New skill
        </button>
      </header>

      {loading ? (
        <div className="enterprise-section">
          <p>Loading the live skill registry…</p>
        </div>
      ) : null}

      {error ? (
        <div className="ent-inline-warning" role="status">
          {error}
          <button type="button" className="ent-secondary-btn" onClick={refresh}>
            Refresh
          </button>
        </div>
      ) : null}

      {payload ? (
        <SkillCommandPanel
          payload={payload}
          mode="ask"
          onRunCommand={handleCommand}
          onUseCommand={onUseSkill ? handleUse : undefined}
          disabled={busy}
        />
      ) : null}

      {payload && payload.skills.length === 0 ? (
        <div className="enterprise-section">
          <p>
            No skills are registered yet. Ask Alan to create a draft skill from a verified
            conversation.
          </p>
        </div>
      ) : null}
    </section>
  );
}
