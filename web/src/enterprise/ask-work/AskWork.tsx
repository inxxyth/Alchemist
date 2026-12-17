import { useEffect, useState } from "react";

import {
  formatDate,
  plainOutputKind,
  plainSourceKind,
  plainThreadSourceTitle,
} from "../plain";
import type { ApprovalItem, InvestigationArtifact, WorkspaceThread } from "../types";
import { AskPanel } from "./AskPanel";
import { WorkPanel } from "./WorkPanel";

type Mode = "chat_research" | "work";

export function AskWork({
  thread,
  artifact,
  onModeChange,
  onOpenApprovals,
  approvalItems,
  workPreset,
  askPreset,
  onApprovalsChanged,
  onPresetApplied,
  onAskPresetApplied,
}: {
  thread: WorkspaceThread;
  artifact?: InvestigationArtifact;
  onModeChange?: (mode: Mode) => void;
  onOpenApprovals?: (approvalId?: string) => void;
  approvalItems?: Record<string, ApprovalItem>;
  workPreset?: { goal: string; nonce: number } | null;
  askPreset?: { question: string; nonce: number } | null;
  onApprovalsChanged?: () => void;
  onPresetApplied?: () => void;
  onAskPresetApplied?: () => void;
}) {
  const [mode, setMode] = useState<Mode>(thread.mode);

  useEffect(() => {
    if (!workPreset?.nonce) return;
    setMode("work");
    onModeChange?.("work");
  }, [workPreset?.nonce]);

  useEffect(() => {
    if (!askPreset?.nonce) return;
    setMode("chat_research");
    onModeChange?.("chat_research");
  }, [askPreset?.nonce]);

  const selectMode = (next: Mode) => {
    setMode(next);
    onModeChange?.(next);
  };

  return (
    <section className="enterprise-ask-work" data-mode={mode}>
      <header className="ent-view-head ent-ask-head">
        <div className="ent-view-head-main">
          <div className="ent-eyebrow">Ask &amp; Work</div>
          <h2>{thread.title}</h2>
          <p>
            {mode === "chat_research"
              ? "Ask questions, research school records and understand what the data means. Ask mode is read-only."
              : "Delegate a goal. Alan researches, drafts and stages every action for a named person to approve."}
          </p>
        </div>
        <nav className="ent-mode-switch" aria-label="Ask and Work mode">
          <button
            type="button"
            aria-pressed={mode === "chat_research"}
            onClick={() => selectMode("chat_research")}
          >
            Ask / Research
          </button>
          <button
            type="button"
            aria-pressed={mode === "work"}
            onClick={() => selectMode("work")}
          >
            Work
          </button>
        </nav>
      </header>

      {mode === "chat_research" ? (
        <div className="enterprise-workspace-grid">
          <AskPanel
            thread={thread}
            artifact={artifact}
            preset={askPreset}
            onPresetApplied={onAskPresetApplied}
          />
          <aside className="enterprise-outputs-sources">
            <div>
              <h3>Prepared work</h3>
              <ul>
                {thread.outputs.map((output) => (
                  <li key={output.output_id} data-output-id={output.output_id}>
                    <span className="ent-source-kind">{plainOutputKind(output.kind)}</span>
                    <strong>{output.title.replace(/\s+artifact$/i, "")}</strong>
                    <span className="ent-source-meta">
                      {plainOutputKind(output.kind)} · {formatDate(output.created_at)}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <h3>Where this came from</h3>
              <ul>
                {thread.sources.map((source) => (
                  <li key={source.source_id} data-source-id={source.source_id}>
                    <span className="ent-source-kind">{plainSourceKind(source.kind)}</span>
                    <strong>{plainThreadSourceTitle(source.title)}</strong>
                    <span className="ent-source-meta">
                      {plainSourceKind(source.kind)} · updated {formatDate(source.as_of)}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          </aside>
        </div>
      ) : (
        <WorkPanel
          onOpenApprovals={onOpenApprovals}
          approvalItems={approvalItems}
          preset={workPreset}
          onApprovalsChanged={onApprovalsChanged}
          onPresetApplied={onPresetApplied}
        />
      )}
    </section>
  );
}
