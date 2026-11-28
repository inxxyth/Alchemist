import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { AgentRun, AgentStep, Health } from "../api/types";
import {
  DataTable,
  EmptyState,
  ErrorState,
  JsonBlock,
  Loading,
  PageHeader,
  StatusBadge,
  Token,
} from "../components/Ui";
import {
  approvalHref,
  elapsedLabel,
  evidencePaths,
  graphBackendLabel,
  guardrailRows,
  offlineLabel,
  phaseTone,
  planSummary,
  statusTone,
} from "../lib/agent";
import { formatTimestamp, truncate } from "../lib/format";
import { useAsync } from "../lib/useAsync";

const HERO_GOAL =
  "Why did Grade 7 attendance drop this term, and what should we do?";
const UNGROUNDED_GOAL = "What is our carbon footprint?";

const PHASE_LABELS: Record<string, string> = {
  PLAN: "PLAN",
  ACT: "ACT",
  OBSERVE: "OBSERVE",
  VERIFY: "VERIFY",
  REVISE: "REVISE",
  PROPOSE: "PROPOSE",
};

function stepHeadline(step: AgentStep): string {
  const summary = step.observation?.summary;
  if (step.phase === "PLAN") {
    const plan = step.observation?.plan ?? [];
    const version = step.observation?.plan_version;
    return `${plan.length} step${plan.length === 1 ? "" : "s"} planned${
      version ? ` (v${version})` : ""
    }`;
  }
  if (step.phase === "VERIFY") {
    const kinds = step.observation?.evidence_kinds;
    if (Array.isArray(kinds) && kinds.length) return kinds.join(", ");
    return step.observation?.verified ? "evidence verified" : "verification failed";
  }
  if (typeof summary === "string" && summary.trim()) return summary;
  if (step.error_detail) return step.error_detail;
  return step.tool ?? "—";
}

function StepRow({ step }: { step: AgentStep }) {
  const approval = step.approval_id;
  return (
    <li className={`agent-step agent-step-${step.phase.toLowerCase()}`}>
      <span className={`agent-phase agent-phase-${phaseTone(step.phase, step.status)}`}>
        [{PHASE_LABELS[step.phase] ?? step.phase}]
      </span>
      <span className="agent-step-tool">
        {step.tool ? <Token label="tool">{step.tool}</Token> : "—"}
      </span>
      <span className="agent-step-arrow" aria-hidden="true">
        →
      </span>
      <span className="agent-step-body">{stepHeadline(step)}</span>
      <span className="agent-step-meta">
        <StatusBadge tone={phaseTone(step.phase, step.status)}>{step.status}</StatusBadge>
        {step.outbox_id !== null && step.outbox_id !== undefined ? (
          <StatusBadge tone="critical">outbox #{step.outbox_id}</StatusBadge>
        ) : null}
        {typeof step.duration_ms === "number" ? (
          <span className="muted">{step.duration_ms} ms</span>
        ) : null}
        {approval ? (
          <Link
            className="agent-approval-link"
            data-testid="agent-approval-link"
            to={approvalHref(approval)}
          >
            {approval} →
          </Link>
        ) : null}
      </span>
    </li>
  );
}

function Timeline({ run }: { run: AgentRun }) {
  const steps = run.steps ?? [];
  return (
    <section className="card" aria-label="Agent run timeline">
      <div className="agent-plan-line">
        <span className="agent-phase agent-phase-neutral">[PLAN]</span>
        <strong>{planSummary(run)}</strong>
        <span className="muted">{run.intent ?? "intent unknown"}</span>
      </div>
      {steps.length === 0 ? (
        <EmptyState title="No trace rows." detail="The run ended before a step was recorded." />
      ) : (
        <ol className="agent-timeline" data-testid="agent-timeline">
          {steps.map((step) => (
            <StepRow key={`${step.step_no}:${step.phase}`} step={step} />
          ))}
        </ol>
      )}
    </section>
  );
}

function EvidencePanel({ run }: { run: AgentRun }) {
  const paths = evidencePaths(run.steps ?? []);
  return (
    <section className="card agent-panel" aria-label="Verified evidence path">
      <h2>Verified evidence path</h2>
      <p className="agent-notation mono">
        (:Student {"{"}id, Grade{"}"}) -[:HAS_RISK]-&gt; (:RiskFlag {"{"}…{"}"})
        -[:ADDRESSED_BY]-&gt; (:Standard {"{"}Clause …{"}"})
        -[:PART_OF]-&gt; (:Policy {"{"}…{"}"})
      </p>
      <p className="muted">Every number maps to row/node ID — or refuses.</p>
      {paths.length === 0 ? (
        <EmptyState
          title="No four-hop path in this run."
          detail="The run refused rather than present an uncited claim."
        />
      ) : (
        <ul className="agent-paths">
          {paths.slice(0, 5).map((item) => (
            <li key={item.id}>
              <div className="agent-path-hops">
                {item.path.map((hop, index) => (
                  <span key={`${item.id}:${index}`}>
                    {index > 0 ? <span className="agent-hop-arrow">→</span> : null}
                    <Token label="graph hop">{hop}</Token>
                  </span>
                ))}
              </div>
              <span className="muted agent-node-ids ui-expert-only">
                standard {String(item.evidence.standard_node_id ?? "—")} · policy{" "}
                {String(item.evidence.policy_node_id ?? "—")}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function GuardrailPanel({
  proposal,
  fallback,
  refusal,
}: {
  proposal: AgentRun | null;
  fallback: AgentRun;
  refusal: AgentRun | null;
}) {
  const rows = guardrailRows(proposal ?? fallback, refusal);
  const approval =
    proposal
      ? [...(proposal.steps ?? [])]
          .reverse()
          .find((step) => step.phase === "PROPOSE")?.approval_id ?? null
      : null;
  return (
    <section
      className="card agent-panel"
      aria-label="Invariant gate"
      data-testid="agent-guardrails"
    >
      <h2>The invariant gate</h2>
      <dl className="agent-gate">
        {rows.map((row) => (
          <div key={row.label} className={`agent-gate-row tone-${row.tone}`}>
            <dt>{row.label}</dt>
            <dd>
              {row.label === "Staged" && approval ? (
                <Link
                  to={approvalHref(approval)}
                  data-testid="agent-gate-approval"
                >
                  {row.value}
                </Link>
              ) : (
                row.value
              )}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function RefusalBanner({ run }: { run: AgentRun }) {
  return (
    <div className="agent-refusal" role="alert" data-testid="agent-refusal">
      <strong>REFUSED / {run.refusal_code ?? "NO_EVIDENCE"}</strong>
      <span>{run.refusal_reason ?? "No grounded evidence supported an answer."}</span>
      <span className="muted">
        Ungrounded goal: &ldquo;{run.goal}&rdquo; — nothing was drafted from it.
      </span>
    </div>
  );
}


function RunSummary({
  run,
  health,
  elapsed,
}: {
  run: AgentRun;
  health: Health | null;
  elapsed: number | null;
}) {
  const approval =
    [...(run.steps ?? [])]
      .reverse()
      .find((step) => step.phase === "PROPOSE")?.approval_id ?? null;
  return (
    <section
      className="card agent-summary"
      data-testid="agent-summary"
      data-run-id={run.run_id}
      data-run-status={run.status}
    >
      <div className="agent-summary-head">
        <StatusBadge tone={statusTone(run.status)}>{run.status}</StatusBadge>
        <span className="muted">{run.intent ?? "intent unknown"}</span>
        <span className="agent-elapsed" data-testid="agent-elapsed" data-elapsed-ms={elapsed ?? ""}>
          {run.steps_used}/{run.max_steps} steps · {run.llm_calls}/{run.max_llm_calls} LLM
          calls · {elapsedLabel(elapsed)}
        </span>
        <span className="agent-offline-chip" data-testid="agent-offline">
          {offlineLabel(health)}
        </span>
        <span className="muted">graph: {graphBackendLabel(health)}</span>
      </div>
      <p className="agent-goal">{run.goal}</p>
      {run.status === "AWAITING_HUMAN" && approval ? (
        <p className="agent-next">
          Nothing was sent. <Link to={approvalHref(approval)}>Review approval {approval} →</Link>
        </p>
      ) : null}
    </section>
  );
}

export function Agent() {
  const [goal, setGoal] = useState(HERO_GOAL);
  const [run, setRun] = useState<AgentRun | null>(null);
  const [proposalRun, setProposalRun] = useState<AgentRun | null>(null);
  const [elapsed, setElapsed] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [nonce, setNonce] = useState(0);
  const health = useAsync(() => api.health(), [nonce]);
  const history = useAsync(() => api.agentRuns(12), [nonce]);

  useEffect(() => {
    if (!run && history.data?.runs?.length) {
      const newest = history.data.runs[0];
      api
        .agentRun(newest.run_id)
        .then((loaded) => setRun((current) => current ?? loaded))
        .catch(() => undefined);
    }
  }, [history.data, run]);

  const refusal = useMemo(() => {
    const candidates = [...(history.data?.runs ?? [])];
    if (run?.status === "REFUSED") candidates.unshift(run);
    return candidates.find((item) => item.status === "REFUSED") ?? null;
  }, [history.data, run]);

  // Keep the staged proposal visible after a second (refused) run replaces the
  // timeline: the invariant gate is the hero's, the refusal is the new run's.
  useEffect(() => {
    if (run === null) return;
    const hasProposal = (run.steps ?? []).some(
      (step) => step.phase === "PROPOSE" && step.approval_id,
    );
    if (hasProposal) {
      setProposalRun(run);
      return;
    }
    if (proposalRun) return;
    const awaiting = history.data?.runs.find(
      (candidate) => candidate.status === "AWAITING_HUMAN",
    );
    if (!awaiting) return;
    api
      .agentRun(awaiting.run_id)
      .then(setProposalRun)
      .catch(() => undefined);
  }, [run, history.data, proposalRun]);

  async function submit(nextGoal: string) {
    setBusy(true);
    setError(null);
    setElapsed(null);
    const started = performance.now();
    try {
      const result = await api.runAgent(nextGoal);
      setElapsed(performance.now() - started);
      setRun(result);
      setNonce((value) => value + 1);
    } catch (problem) {
      setError(problem);
    } finally {
      setBusy(false);
    }
  }

  async function open(runId: string) {
    setBusy(true);
    setError(null);
    try {
      setRun(await api.agentRun(runId));
      setElapsed(null);
    } catch (problem) {
      setError(problem);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="page">
      <PageHeader
        title="Agent run"
        subtitle="A visible plan, a verified evidence path, and a human gate before anything leaves the school."
        actions={
          <button type="button" className="btn" onClick={() => setNonce((value) => value + 1)}>
            Refresh
          </button>
        }
      />

      <form
        className="card agent-goal-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (!busy) void submit(goal);
        }}
      >
        <label>
          Goal
          <textarea
            data-testid="agent-goal"
            value={goal}
            rows={2}
            onChange={(event) => setGoal(event.target.value)}
          />
        </label>
        <div className="agent-goal-actions">
          <button
            type="submit"
            className="btn btn-primary"
            data-testid="agent-run"
            disabled={busy || goal.trim().length < 3}
          >
            {busy ? "Running…" : "Run"}
          </button>
          <button
            type="button"
            className="btn btn-ghost"
            disabled={busy}
            onClick={() => {
              setGoal(HERO_GOAL);
              void submit(HERO_GOAL);
            }}
          >
            Attendance hero goal
          </button>
          <button
            type="button"
            className="btn btn-ghost"
            disabled={busy}
            data-testid="agent-ungrounded"
            onClick={() => {
              setGoal(UNGROUNDED_GOAL);
              void submit(UNGROUNDED_GOAL);
            }}
          >
            Ask the ungrounded question
          </button>
        </div>
      </form>

      {error ? <ErrorState error={error} onRetry={() => void submit(goal)} /> : null}
      {busy ? <Loading label="Running the audited loop…" /> : null}

      {run ? (
        <>
          <RunSummary run={run} health={health.data} elapsed={elapsed} />
          {refusal ? <RefusalBanner run={refusal} /> : null}
          <div className="agent-grid">
            <Timeline run={run} />
            <div className="agent-column">
              <GuardrailPanel
                proposal={proposalRun}
                fallback={run}
                refusal={refusal}
              />
              <EvidencePanel run={run} />
            </div>
          </div>
          <section className="card">
            <h2>Recent runs</h2>
            <DataTable<AgentRun>
              columns={[
                { key: "run_id", header: "Run" },
                {
                  key: "goal",
                  header: "Goal",
                  render: (row) => truncate(row.goal, 80),
                },
                {
                  key: "status",
                  header: "Status",
                  render: (row) => (
                    <StatusBadge tone={statusTone(row.status)}>{row.status}</StatusBadge>
                  ),
                },
                {
                  key: "started_at",
                  header: "Started",
                  render: (row) => formatTimestamp(String(row.started_at ?? "")),
                },
                {
                  key: "open",
                  header: "",
                  render: (row) => (
                    <button
                      type="button"
                      className="btn btn-ghost"
                      onClick={() => void open(row.run_id)}
                    >
                      Open
                    </button>
                  ),
                },
              ]}
              rows={history.data?.runs ?? []}
              rowKey={(row) => row.run_id}
              empty="No runs recorded yet."
              caption={`${history.data?.count ?? 0} run(s) for ${history.data?.school_id ?? "this school"}`}
            />
          </section>
          <JsonBlock value={run} label="View raw run trace" />
        </>
      ) : history.loading ? (
        <Loading label="Loading recent runs…" />
      ) : (
        <EmptyState
          title="No run selected."
          detail="Type a goal above — the plan, tool trace and evidence path appear here."
        />
      )}
    </div>
  );
}
