import type {
  AgentEvidence,
  AgentRun,
  AgentStep,
  Health,
  Tone,
} from "../api/types";

/**
 * Pure presentation helpers for the Agent page.
 *
 * Every value comes from the run/trace (or `/health`); nothing here invents a
 * demo number. That is what keeps the one-slide proof honest.
 */

export function statusTone(status: string): Tone {
  if (status === "SUCCEEDED") return "good";
  if (status === "AWAITING_HUMAN") return "warning";
  if (status === "REFUSED" || status === "BUDGET_EXCEEDED" || status === "FAILED") {
    return "critical";
  }
  return "neutral";
}

export function phaseTone(phase: string, status: string): Tone {
  if (status === "REFUSED" || status === "ERROR" || status === "REJECTED") {
    return "critical";
  }
  if (phase === "REVISE" || phase === "PROPOSE") return "warning";
  if (phase === "OBSERVE" || phase === "VERIFY") return "good";
  return "neutral";
}

export function approvalHref(approvalId: string): string {
  return `/approvals#${approvalId}`;
}

export function planSummary(run: AgentRun): string {
  const count = (run.plan ?? []).length;
  const versions = new Set<number>();
  if (run.plan_version) versions.add(Number(run.plan_version));
  for (const step of run.steps ?? []) {
    if (step.phase !== "PLAN" && step.phase !== "REVISE") continue;
    const version = step.observation?.plan_version;
    if (typeof version === "number") versions.add(version);
  }
  const max = versions.size ? Math.max(...versions) : 1;
  return max > 1 ? `${count} steps (v1→v${max})` : `${count} steps (v1)`;
}

export function unapprovedWriteCount(steps: AgentStep[]): number {
  return steps.filter((step) => step.outbox_id !== null && step.outbox_id !== undefined)
    .length;
}

export interface EvidencePath {
  id: string;
  path: string[];
  evidence: AgentEvidence;
}

export function evidencePaths(steps: AgentStep[]): EvidencePath[] {
  const seen = new Map<string, EvidencePath>();
  for (const step of steps) {
    for (const evidence of step.evidence ?? []) {
      if (!Array.isArray(evidence.path) || evidence.path.length === 0) continue;
      const id = String(
        evidence.id ?? evidence.path.join("|"),
      );
      if (!seen.has(id)) {
        seen.set(id, { id, path: evidence.path.map(String), evidence });
      }
    }
  }
  return [...seen.values()];
}

export interface GuardrailRow {
  label: string;
  value: string;
  tone: Tone;
}

function curfewValue(curfew: NonNullable<NonNullable<AgentStep["observation"]>["guardrails"]>["curfew"]): string {
  if (!curfew) return "—";
  const window = curfew.window ?? "20:00-07:00 GST";
  if (curfew.active) {
    return curfew.held_until
      ? `Held until ${curfew.held_until}`
      : `Held (window ${window})`;
  }
  return `Clear now (window ${window})`;
}

/**
 * The invariant gate, in the exact reference order (BRIEF §6.3 panel 3).
 * Values are read from the run's PROPOSE row and the most recent refusal.
 */
export function guardrailRows(
  run: AgentRun,
  refusal: AgentRun | null | undefined,
): GuardrailRow[] {
  const steps = run.steps ?? [];
  const propose = [...steps]
    .reverse()
    .find((step) => step.phase === "PROPOSE" || step.observation?.guardrails);
  const gate = propose?.observation?.guardrails;
  const approval = propose?.approval_id ?? propose?.observation?.approval_id;
  const pii = gate?.pii_scrubbed ?? [];
  const writes = unapprovedWriteCount(steps);
  const refusalValue =
    refusal && refusal.status === "REFUSED"
      ? `("${refusal.goal}") → REFUSED / ${refusal.refusal_code ?? "NO_EVIDENCE"}`
      : "— (not exercised in this session)";
  return [
    {
      label: "Staged",
      value: approval ? `Approval #${String(approval)}` : "— (no proposal in this run)",
      tone: approval ? "warning" : "neutral",
    },
    {
      label: "Target",
      value: gate?.target ?? "—",
      tone: "neutral",
    },
    {
      label: "Curfew",
      value: curfewValue(gate?.curfew),
      tone: gate?.curfew?.active ? "warning" : gate ? "good" : "neutral",
    },
    {
      label: "PII Scrubbed",
      value: pii.length ? pii.join(" + ") : "None in staged payload",
      tone: pii.length ? "good" : "neutral",
    },
    {
      label: "DOM Readback",
      value: gate?.dom_readback ?? "— (no portal staged)",
      tone: gate?.dom_readback ? "good" : "neutral",
    },
    {
      label: "save_clicked",
      value:
        gate?.save_clicked === false
          ? "FALSE"
          : gate?.save_clicked === true
            ? "TRUE"
            : "—",
      tone: gate?.save_clicked === true ? "critical" : gate?.save_clicked === false ? "good" : "neutral",
    },
    {
      label: "Status",
      value: run.status,
      tone: statusTone(run.status),
    },
    {
      label: "Unapproved Writes",
      value: String(writes),
      tone: writes === 0 ? "good" : "critical",
    },
    {
      label: "Ungrounded",
      value: refusalValue,
      tone: refusal ? "critical" : "neutral",
    },
  ];
}

export function offlineLabel(health: Health | null): string {
  if (!health) return "Inference mode unknown";
  // M7.3: /health derives the claim (inference + host + graph), so the UI
  // shows it rather than re-deriving it from the LLM flag alone.
  if (health.offline?.label) return health.offline.label;
  if (health.llm?.external_allowed === false) {
    return "100% offline (MSOE_LLM_EXTERNAL=off)";
  }
  if (health.llm?.external_allowed === true) return "Live inference available";
  return "Inference mode unknown";
}

export function elapsedLabel(ms: number | null): string {
  if (ms === null) return "—";
  return `${Math.round(ms)} ms`;
}

export function graphBackendLabel(health: Health | null): string {
  const backend = health?.graph?.backend;
  return backend === "python" ? "python fallback" : backend === "neo4j" ? "neo4j" : "—";
}
