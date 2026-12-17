import { useCallback, useEffect, useRef, useState } from "react";
import type { KeyboardEvent, RefObject } from "react";

import { fetchSkills, runSkillCommand } from "../api/skills";
import type { SkillSummary } from "../types";
import { plainSkillRefusal, plainSkillStatus } from "./plainSkills";
import {
  clampPaletteHighlight,
  isSkillPaletteTrigger,
  movePaletteHighlight,
  skillInvokeCommand,
} from "./skillPaletteState";

export function SkillUsedBadge({ name }: { name: string }) {
  return (
    <div className="ent-skill-used">
      <span className="ent-skill-used-label">Using skill</span>
      <strong>{name}</strong>
    </div>
  );
}

export function SkillPalette({
  id,
  open,
  skills,
  activeIndex,
  loading,
  busy,
  error,
  notice,
  onHover,
  onSelect,
}: {
  id: string;
  open: boolean;
  skills: SkillSummary[];
  activeIndex: number;
  loading?: boolean;
  busy?: boolean;
  error?: string | null;
  notice?: string | null;
  onHover: (index: number) => void;
  onSelect: (skill: SkillSummary) => void;
}) {
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const container = listRef.current;
    if (!container) return;
    const selected = container.querySelector<HTMLElement>(
      '[role="option"][aria-selected="true"]',
    );
    if (!selected) return;
    const containerRect = container.getBoundingClientRect();
    const selectedRect = selected.getBoundingClientRect();
    if (selectedRect.top < containerRect.top) {
      container.scrollTop -= containerRect.top - selectedRect.top;
    } else if (selectedRect.bottom > containerRect.bottom) {
      container.scrollTop += selectedRect.bottom - containerRect.bottom;
    }
  }, [open, activeIndex, skills]);

  if (!open && !notice) return null;
  return (
    <>
      {open ? (
        <div
          className="ent-skill-palette"
          id={id}
          role="listbox"
          aria-label="Available skills"
          aria-busy={busy ? "true" : "false"}
        >
          {loading && skills.length === 0 ? (
            <div className="ent-skill-palette-empty">Loading skills…</div>
          ) : null}
          {error ? (
            <div className="ent-skill-palette-empty ent-skill-palette-error">
              {error}
            </div>
          ) : null}
          {!loading && !error && skills.length === 0 ? (
            <div className="ent-skill-palette-empty">
              No skills yet. Ask Alan to save a new skill from a conversation with
              checked sources.
            </div>
          ) : null}
          {skills.length > 0 ? (
            <div className="ent-skill-palette-list" ref={listRef}>
              {skills.map((skill, index) => {
                const highlighted = index === activeIndex;
                const evals = skill.validation.eval_results ?? [];
                const passed = evals.filter((item) => item.passed).length;
                const scanClean = (skill.validation.scan_findings ?? []).length === 0;
                return (
                  <div
                    key={skill.skill_id}
                    id={`${id}-${skill.skill_id}`}
                    role="option"
                    aria-selected={highlighted}
                    data-skill-id={skill.skill_id}
                    data-skill-status={skill.status}
                    className={
                      highlighted
                        ? "ent-skill-option is-highlighted"
                        : "ent-skill-option"
                    }
                    onMouseEnter={() => onHover(index)}
                    onMouseDown={(event) => {
                      event.preventDefault();
                      onSelect(skill);
                    }}
                  >
                    <div className="ent-skill-option-main">
                      <span className="ent-skill-option-name">{skill.name}</span>
                      <span
                        className={
                          skill.active
                            ? "ent-skill-status is-active"
                            : "ent-skill-status"
                        }
                      >
                        {plainSkillStatus(skill)}
                      </span>
                    </div>
                    <p className="ent-skill-option-desc">{skill.description}</p>
                    <div className="ent-skill-option-meta">
                      <span>
                        Safety check: {scanClean ? "passed" : "failed"}
                      </span>
                      <span>
                        Checks: {passed} of {evals.length} passed
                      </span>
                      {!skill.active && skill.ready_to_activate ? (
                        <span>Press Enter to turn it on</span>
                      ) : null}
                    </div>
                  </div>
                );
              })}
            </div>
          ) : null}
          <div className="ent-skill-palette-foot">
            {busy
              ? "Checking the skill before turning it on…"
              : "Use ↑ ↓ to choose · Enter to select · Esc to close"}
          </div>
        </div>
      ) : null}
      {notice ? (
        <p className="ent-skill-palette-notice" role="status">
          {notice}
        </p>
      ) : null}
    </>
  );
}

export function useSkillPalette({
  value,
  setValue,
  inputRef,
  disabled = false,
  onSubmit,
}: {
  value: string;
  setValue: (next: string) => void;
  inputRef: RefObject<HTMLInputElement | null>;
  disabled?: boolean;
  onSubmit: (text: string, displayText?: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [skills, setSkills] = useState<SkillSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [highlight, setHighlight] = useState(0);
  const busyRef = useRef(false);

  useEffect(() => {
    let alive = true;
    fetchSkills()
      .then((payload) => {
        if (!alive) return;
        setSkills(payload.skills ?? []);
        setLoading(false);
      })
      .catch(() => {
        if (!alive) return;
        setLoading(false);
        setError(
          "Skills aren't available right now. Make sure the preview service is running.",
        );
      });
    return () => {
      alive = false;
    };
  }, []);

  const selectSkill = useCallback(
    (skill: SkillSummary) => {
      if (disabled || busyRef.current) return;
      if (skill.active) {
        setValue(skillInvokeCommand(skill));
        setOpen(false);
        setNotice(null);
        inputRef.current?.focus();
        return;
      }
      busyRef.current = true;
      setBusy(true);
      setNotice(null);
      runSkillCommand(skill.activate_command)
        .then((result) => {
          busyRef.current = false;
          setBusy(false);
          if (result.kind === "skill_activated") {
            const activated = result.skill;
            setSkills((current) =>
              current.map((item) =>
                item.skill_id === skill.skill_id
                  ? {
                      ...item,
                      ...(activated ?? {}),
                      active: true,
                      status: "active",
                      ready_to_activate: true,
                    }
                  : item,
              ),
            );
            setValue(skillInvokeCommand(skill));
            setOpen(false);
            setNotice(
              `${skill.name} is now on. Add what you want it to do after the command and press Enter.`,
            );
            inputRef.current?.focus();
            return;
          }
          setNotice(
            result.refusal
              ? plainSkillRefusal(result)
              : "Alan couldn't turn on that skill just now.",
          );
        })
        .catch((err: unknown) => {
          busyRef.current = false;
          setBusy(false);
          setNotice(
            err instanceof Error && err.message
              ? err.message
              : "Alan couldn't turn on that skill. Please try again.",
          );
        });
    },
    [disabled, inputRef, setValue],
  );

  const handleChange = useCallback(
    (next: string) => {
      setValue(next);
      setNotice(null);
      if (isSkillPaletteTrigger(next)) {
        setHighlight((current) => clampPaletteHighlight(current, skills.length));
        setOpen(true);
      } else if (isSkillPaletteTrigger(value)) {
        setOpen(false);
      }
    },
    [setValue, skills.length, value],
  );

  const handleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLInputElement>) => {
      if (!open) return;
      if (event.key === "ArrowDown") {
        event.preventDefault();
        setHighlight((current) =>
          movePaletteHighlight(current, 1, skills.length),
        );
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        setHighlight((current) =>
          movePaletteHighlight(current, -1, skills.length),
        );
      } else if (event.key === "Enter") {
        event.preventDefault();
        const chosen = skills[highlight];
        if (chosen) selectSkill(chosen);
      } else if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
      } else if (event.key === "Tab") {
        setOpen(false);
      }
    },
    [highlight, open, selectSkill, skills],
  );

  const handleSubmit = useCallback(
    (event?: { preventDefault: () => void }) => {
      event?.preventDefault();
      if (disabled) return;
      if (open && isSkillPaletteTrigger(value) && skills.length > 0) {
        const chosen = skills[clampPaletteHighlight(highlight, skills.length)];
        if (chosen) selectSkill(chosen);
        return;
      }
      if (isSkillPaletteTrigger(value)) {
        setOpen(true);
        inputRef.current?.focus();
        return;
      }
      setOpen(false);
      setNotice(null);
      onSubmit(value.trim(), value.trim());
    },
    [disabled, highlight, inputRef, onSubmit, open, selectSkill, skills, value],
  );

  const pickFromButton = useCallback(() => {
    if (disabled) return;
    setValue("/skills");
    setNotice(null);
    setHighlight((current) => clampPaletteHighlight(current, skills.length));
    setOpen(true);
    inputRef.current?.focus();
  }, [disabled, inputRef, setValue, skills.length]);

  return {
    open,
    skills,
    highlight,
    loading,
    busy,
    error,
    notice,
    handleChange,
    handleKeyDown,
    handleSubmit,
    openPalette: pickFromButton,
    selectSkill,
    setHighlight,
  };
}
