import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

import "../enterprise.css";
import { ApprovalInbox } from "../approvals/ApprovalInbox";
import { fetchApprovals } from "../api/approvals";
import { fetchToday } from "../api/today";
import { AskWork } from "../ask-work/AskWork";
import { InvestigationCanvas } from "../canvas/InvestigationCanvas";
import { Investigate } from "../investigate/Investigate";
import { SkillLibrary } from "../skills/SkillLibrary";
import { formatDate } from "../plain";
import { SourceDetail } from "../today/SourceDetail";
import { Today } from "../today/Today";
import type {
  ApprovalDecisionResponse,
  ApprovalItem,
  ApprovalsResponse,
  InvestigationArtifact,
  RefusalPayload,
  TodayCard,
  TodayViewData,
  WorkspaceThread,
} from "../types";
import fixtures from "./fixtures.json";

interface ReviewFixtures {
  meta: { synthetic: boolean; note: string; generated_for: string };
  attendance: InvestigationArtifact;
  assessment: InvestigationArtifact;
  refusal: RefusalPayload;
  today: TodayViewData;
  thread: WorkspaceThread;
}

const data = fixtures as unknown as ReviewFixtures;

type ViewKey =
  | "investigate"
  | "attendance"
  | "assessment"
  | "refusal"
  | "today"
  | "approvals"
  | "askwork"
  | "skills";
type IconKey =
  | "spark"
  | "today"
  | "inbox"
  | "chat"
  | "search"
  | "layers"
  | "book"
  | "shield";

function Icon({ name }: { name: IconKey }) {
  const common = {
    viewBox: "0 0 20 20",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.5,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
  };
  if (name === "spark") {
    return (
      <svg className="review-nav-icon" {...common} aria-hidden="true">
        <path d="M10 2.5 11.8 8.2 17.5 10 11.8 11.8 10 17.5 8.2 11.8 2.5 10 8.2 8.2z" />
        <path d="M15.6 3.2v2.8M14.2 4.6h2.8" />
      </svg>
    );
  }
  if (name === "today") {
    return (
      <svg className="review-nav-icon" {...common} aria-hidden="true">
        <rect x="3" y="4" width="14" height="13" rx="3" />
        <path d="M3 8h14M7 2.7v3M13 2.7v3" />
      </svg>
    );
  }
  if (name === "inbox") {
    return (
      <svg className="review-nav-icon" {...common} aria-hidden="true">
        <rect x="3" y="4.5" width="14" height="11" rx="2.5" />
        <path d="M3 11h4l1.2 1.8h3.6L13 11h4" />
        <path d="M8.2 7.6h3.6M10 6.2v2.8" />
      </svg>
    );
  }
  if (name === "chat") {
    return (
      <svg className="review-nav-icon" {...common} aria-hidden="true">
        <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3h7A2.5 2.5 0 0 1 16 5.5v5A2.5 2.5 0 0 1 13.5 13H9l-3.5 3v-3A2.5 2.5 0 0 1 3 10.5z" />
      </svg>
    );
  }
  if (name === "search") {
    return (
      <svg className="review-nav-icon" {...common} aria-hidden="true">
        <circle cx="8.8" cy="8.8" r="5.2" />
        <path d="m12.8 12.8 3.7 3.7" />
      </svg>
    );
  }
  if (name === "layers") {
    return (
      <svg className="review-nav-icon" {...common} aria-hidden="true">
        <path d="m10 3 7 3.6-7 3.6-7-3.6zM3 10l7 3.6 7-3.6M3 13.4l7 3.6 7-3.6" />
      </svg>
    );
  }
  if (name === "book") {
    return (
      <svg className="review-nav-icon" {...common} aria-hidden="true">
        <path d="M4 4.5A1.5 1.5 0 0 1 5.5 3H10v14H5.5A1.5 1.5 0 0 0 4 18.5zM16 4.5A1.5 1.5 0 0 0 14.5 3H10v14h4.5a1.5 1.5 0 0 1 1.5 1.5z" />
      </svg>
    );
  }
  return (
    <svg className="review-nav-icon" {...common} aria-hidden="true">
      <path d="M10 2.8 16 5v4.4c0 3.6-2.4 6.5-6 7.8-3.6-1.3-6-4.2-6-7.8V5z" />
      <path d="m7.4 10 1.8 1.8 3.4-3.5" />
    </svg>
  );
}

const VIEWS: {
  key: ViewKey;
  label: string;
  hint: string;
  eyebrow: string;
  title: string;
  description: string;
  icon: IconKey;
  group: "Workspace" | "Trust";
}[] = [
  {
    key: "investigate",
    label: "Investigate",
    hint: "Ask anything about your school",
    eyebrow: "INVESTIGATE",
    title: "Investigate anything",
    description:
      "Ask a question in plain English; Alan plans the scope, checks the records and opens the full answer.",
    icon: "spark",
    group: "Workspace",
  },
  {
    key: "today",
    label: "Today",
    hint: "Your day at a glance",
    eyebrow: "TODAY",
    title: "Today",
    description: "What needs you now, what is waiting for approval, and what can wait.",
    icon: "today",
    group: "Workspace",
  },
  {
    key: "approvals",
    label: "Approval inbox",
    hint: "Approve, reject or keep for later",
    eyebrow: "APPROVAL INBOX",
    title: "Approval inbox",
    description:
      "Review complete cards for every action waiting for a named person to decide.",
    icon: "inbox",
    group: "Workspace",
  },
  {
    key: "askwork",
    label: "Ask & Work",
    hint: "Questions, research and work",
    eyebrow: "ASK & WORK",
    title: "Ask & Work",
    description:
      "Ask a question and get a clear answer with the evidence behind it, or prepare work for approval.",
    icon: "chat",
    group: "Workspace",
  },
  {
    key: "attendance",
    label: "Attendance review",
    hint: "Why attendance changed",
    eyebrow: "ATTENDANCE REVIEW",
    title: "Attendance investigation",
    description: "A plain-language answer, the numbers behind it and what you can do next.",
    icon: "search",
    group: "Workspace",
  },
  {
    key: "assessment",
    label: "Assessment review",
    hint: "Why scores changed",
    eyebrow: "ASSESSMENT REVIEW",
    title: "Assessment investigation",
    description: "The same review view, used for a different subject.",
    icon: "layers",
    group: "Workspace",
  },
  {
    key: "skills",
    label: "Skill Library",
    hint: "Drafts waiting for review",
    eyebrow: "SKILL LIBRARY",
    title: "Skill Library",
    description: "Skills start as drafts. A person reviews them before anything becomes active.",
    icon: "book",
    group: "Workspace",
  },
  {
    key: "refusal",
    label: "When Alan declines",
    hint: "A clear answer when data is missing",
    eyebrow: "CLEAR ANSWER",
    title: "When Alan declines",
    description: "A refusal still helps: what is missing, why, and what to try next.",
    icon: "shield",
    group: "Trust",
  },
];

const GROUPS: ("Workspace" | "Trust")[] = ["Workspace", "Trust"];

function App() {
  const [view, setView] = useState<ViewKey>("investigate");
  const [collapsed, setCollapsed] = useState(false);
  const [detailCard, setDetailCard] = useState<TodayCard | null>(null);
  const [approvalFocus, setApprovalFocus] = useState<string | null>(null);
  const [preset, setPreset] = useState<{ question: string; nonce: number }>({
    question: "",
    nonce: 0,
  });
  const [today, setToday] = useState<TodayViewData>(data.today);
  const [approvalsState, setApprovalsState] = useState<ApprovalsResponse | null>(null);
  const [workPreset, setWorkPreset] = useState<{ goal: string; nonce: number } | null>(null);
  const [askPreset, setAskPreset] = useState<{ question: string; nonce: number } | null>(
    null,
  );
  const current = VIEWS.find((item) => item.key === view) ?? VIEWS[0];

  const refreshPlatform = () => {
    Promise.all([fetchApprovals(), fetchToday()])
      .then(([approvalsResponse, todayView]) => {
        setApprovalsState(approvalsResponse);
        setToday(todayView);
      })
      .catch(() => {
        /* keep the sample fallback when the preview API is offline */
      });
  };

  useEffect(() => {
    refreshPlatform();
  }, []);

  useEffect(() => {
    if (view !== "today") return;
    fetchToday()
      .then(setToday)
      .catch(() => {
        /* keep the current view if the preview API is offline */
      });
  }, [view]);

  const handleApprovalChanged = (response: ApprovalDecisionResponse) => {
    setApprovalsState({ approvals: response.approvals, counts: response.counts });
    if (response.today) {
      setToday(response.today);
    } else {
      fetchToday()
        .then(setToday)
        .catch(() => {
          /* the decision is still recorded in the inbox */
        });
    }
  };

  const selectView = (next: ViewKey) => {
    setDetailCard(null);
    setApprovalFocus(null);
    setWorkPreset(null);
    setAskPreset(null);
    setView(next);
    try {
      window.location.hash = `#/${next}`;
    } catch {
      /* hash updates are optional */
    }
  };

  const openInvestigation = (question: string) => {
    setDetailCard(null);
    setApprovalFocus(null);
    setWorkPreset(null);
    setAskPreset(null);
    setPreset((value) => ({ question, nonce: value.nonce + 1 }));
    setView("investigate");
    try {
      window.location.hash = "#/investigate";
    } catch {
      /* hash updates are optional */
    }
  };

  const openApproval = (approvalId?: string) => {
    setDetailCard(null);
    setWorkPreset(null);
    setAskPreset(null);
    setApprovalFocus(approvalId ?? null);
    setView("approvals");
    try {
      window.location.hash = "#/approvals";
    } catch {
      /* hash updates are optional */
    }
  };

  const openWork = (goal: string) => {
    setDetailCard(null);
    setApprovalFocus(null);
    setAskPreset(null);
    setWorkPreset((value) => ({ goal, nonce: (value?.nonce ?? 0) + 1 }));
    setView("askwork");
    try {
      window.location.hash = "#/askwork";
    } catch {
      /* hash updates are optional */
    }
  };

  const openAskCommand = (command: string) => {
    setDetailCard(null);
    setApprovalFocus(null);
    setWorkPreset(null);
    setAskPreset((value) => ({ question: command, nonce: (value?.nonce ?? 0) + 1 }));
    setView("askwork");
    try {
      window.location.hash = "#/askwork";
    } catch {
      /* hash updates are optional */
    }
  };

  const useSkill = (command: string, mode: "ask" | "work") => {
    if (mode === "work") {
      openWork(command);
    } else {
      openAskCommand(command);
    }
  };

  const approvalItems: Record<string, ApprovalItem> = {};
  if (approvalsState) {
    for (const item of approvalsState.approvals) {
      approvalItems[item.approval_id] = item;
    }
  }
  const fallbackPending = today.cards.filter(
    (card) =>
      card.source_type === "approval" &&
      (card.approval_status ?? "PENDING_HUMAN_APPROVAL") === "PENDING_HUMAN_APPROVAL" &&
      !card.approval_deferred,
  ).length;
  const pendingApprovalCount = approvalsState?.counts.pending ?? fallbackPending;

  const approvalCards = today.cards.filter((card) => card.source_type === "approval");
  const approvalIndex = detailCard
    ? approvalCards.findIndex((card) => card.card_id === detailCard.card_id)
    : -1;
  const detailAction = approvalIndex >= 0 ? data.attendance.actions[approvalIndex] : undefined;

  return (
    <div className={collapsed ? "review-shell is-collapsed" : "review-shell"}>
      <nav className="review-nav" aria-label="Main sections">
        <div className="review-brand">
          <div className="review-brand-main">
            <span className="review-mark" aria-hidden="true">
              A
            </span>
            <span className="review-brand-text">
              <span className="review-brand-name">ALAN</span>
              <span className="review-brand-sub">School assistant</span>
            </span>
          </div>
          <button
            type="button"
            className="review-collapse"
            title={collapsed ? "Expand sidebar" : "Minimize sidebar"}
            aria-label={collapsed ? "Expand sidebar" : "Minimize sidebar"}
            aria-expanded={!collapsed}
            onClick={() => setCollapsed((value) => !value)}
          >
            <svg width="13" height="13" viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="M10 3 5 8l5 5"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.6"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </button>
        </div>

        <div className="review-synthetic">
          <span className="review-pill">Sample data</span>
          <div className="review-synthetic-copy">
            Preview screens with made-up school data. Nothing here is connected to a real school.
          </div>
        </div>

        {GROUPS.map((group) => (
          <div className="review-nav-group" key={group}>
            <div className="review-nav-label">{group}</div>
            {VIEWS.filter((item) => item.group === group).map((item) => (
              <button
                key={item.key}
                type="button"
                className={view === item.key ? "review-nav-item active" : "review-nav-item"}
                title={`${item.label} — ${item.hint}`}
                aria-current={view === item.key ? "page" : undefined}
                onClick={() => selectView(item.key)}
              >
                <Icon name={item.icon} />
                <span className="review-nav-text">
                  <span className="review-nav-title">{item.label}</span>
                  <span className="review-nav-hint">{item.hint}</span>
                </span>
                {item.key === "approvals" && pendingApprovalCount > 0 ? (
                  <span
                    className="review-nav-count"
                    data-nav-count="approvals"
                    aria-label={`${pendingApprovalCount} waiting for approval`}
                  >
                    {pendingApprovalCount}
                  </span>
                ) : null}
              </button>
            ))}
          </div>
        ))}

        <div className="review-side-foot">
          <div>Preview only · sample data</div>
          <div>Works offline · nothing is sent without approval</div>
        </div>
      </nav>

      <div className="review-main-shell">
        <header className="review-topbar">
          <div className="review-topbar-left">
            <div className="review-crumb">
              Alan preview <span>/</span> Sample
            </div>
            <div className="review-top-title">{current.title}</div>
            <div className="review-top-sub">{current.hint}</div>
          </div>
          <div className="review-topbar-right">
            <span className="review-chip is-gold">Sample data</span>
            <span className="review-chip">Works offline</span>
            <span className="review-chip is-coral">Approval required</span>
          </div>
        </header>

        <div className="review-fixture-bar">
          <div className="review-fixture-note">
            <svg width="16" height="16" viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
              <circle cx="10" cy="10" r="7.5" />
              <path d="M10 9v4.5M10 6.4v.2" />
            </svg>
            <span>
              Sample review data — no real student records. Prepared {formatDate(data.meta.generated_for)}.
              Use the menu to look through each screen.
            </span>
          </div>
        </div>

        <main className="review-main">
          <div className="review-view" key={detailCard ? `detail-${detailCard.card_id}` : view}>
            {detailCard ? (
              <SourceDetail
                card={detailCard}
                action={detailAction}
                onBack={() => setDetailCard(null)}
                onOpenReview={() => selectView("attendance")}
                onInvestigate={openInvestigation}
              />
            ) : null}
            {!detailCard && view === "investigate" ? <Investigate preset={preset} /> : null}
            {!detailCard && view === "today" ? (
              <Today
                view={today}
                onOpenSource={(card) => {
                  if (card.source_type === "approval" && card.approval_id) {
                    openApproval(card.approval_id);
                  } else {
                    setDetailCard(card);
                  }
                }}
              />
            ) : null}
            {!detailCard && view === "approvals" ? (
              <ApprovalInbox
                focusApprovalId={approvalFocus}
                onChanged={handleApprovalChanged}
                onReviseRejection={openWork}
              />
            ) : null}
            {!detailCard && view === "askwork" ? (
              <AskWork
                thread={data.thread}
                artifact={data.attendance}
                onOpenApprovals={openApproval}
                approvalItems={approvalItems}
                workPreset={workPreset}
                askPreset={askPreset}
                onApprovalsChanged={refreshPlatform}
                onPresetApplied={() => setWorkPreset(null)}
                onAskPresetApplied={() => setAskPreset(null)}
              />
            ) : null}
            {!detailCard && view === "attendance" ? (
              <InvestigationCanvas artifact={data.attendance} />
            ) : null}
            {!detailCard && view === "assessment" ? (
              <InvestigationCanvas artifact={data.assessment} />
            ) : null}
            {!detailCard && view === "refusal" ? (
              <InvestigationCanvas refusal={data.refusal} />
            ) : null}
            {!detailCard && view === "skills" ? (
              <SkillLibrary
                onUseSkill={useSkill}
                onCreateSkill={() => openAskCommand("/create skill ")}
              />
            ) : null}
          </div>
        </main>
      </div>
    </div>
  );
}

const root = document.getElementById("root");
if (!root) {
  throw new Error("review root element is missing");
}
createRoot(root).render(<App />);
