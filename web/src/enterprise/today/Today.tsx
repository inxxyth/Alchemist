import {
  formatDate,
  formatDateTime,
  plainActor,
  plainCardSummary,
  plainCardTitle,
  plainPriority,
  plainSourceLinkLabel,
  plainText,
  plainWhySeeing,
} from "../plain";
import type { TodayCard, TodayViewData } from "../types";

const BUCKET_ORDER = [
  "DECIDE_NOW",
  "APPROVE",
  "KEPT_LATER",
  "REVIEW_TODAY",
  "FYI",
  "WATCHING",
  "SETTLED",
] as const;

const BUCKET_META: Record<string, { label: string; pill: string; tone: string }> = {
  DECIDE_NOW: { label: "Decisions needed", pill: "Decision needed", tone: "is-coral" },
  APPROVE: { label: "Waiting for approval", pill: "Waiting for approval", tone: "is-gold" },
  KEPT_LATER: { label: "Kept for later", pill: "Kept for later", tone: "" },
  REVIEW_TODAY: { label: "Review today", pill: "Review today", tone: "is-review" },
  FYI: { label: "For your information", pill: "Good to know", tone: "" },
  WATCHING: { label: "Watching", pill: "Watching", tone: "" },
  SETTLED: { label: "Recently decided", pill: "Decided", tone: "" },
};

function bucketKeys(view: TodayViewData): string[] {
  const keys = new Set<string>([
    ...BUCKET_ORDER,
    ...Object.keys(view.counts),
    ...view.cards.map((c) => c.bucket),
  ]);
  return [...keys].sort((a, b) => {
    const ia = BUCKET_ORDER.indexOf(a as (typeof BUCKET_ORDER)[number]);
    const ib = BUCKET_ORDER.indexOf(b as (typeof BUCKET_ORDER)[number]);
    return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
  });
}

function labelFor(bucket: string): string {
  return BUCKET_META[bucket]?.label ?? bucket.replaceAll("_", " ").toLowerCase();
}

function pillClass(bucket: string): string {
  const tone = BUCKET_META[bucket]?.tone ?? "";
  return tone ? `ent-bucket-pill ${tone}` : "ent-bucket-pill";
}

function approvalStatusOf(card: TodayCard): string | null {
  if (card.source_type !== "approval") return null;
  return (card.approval_status ?? "PENDING_HUMAN_APPROVAL").toUpperCase();
}

function cardPill(card: TodayCard): { label: string; className: string } {
  const status = approvalStatusOf(card);
  if (status === "APPROVED") return { label: "Approved", className: "ent-bucket-pill is-approved" };
  if (status === "REJECTED") return { label: "Rejected", className: "ent-bucket-pill is-rejected" };
  if (status && status !== "PENDING_HUMAN_APPROVAL" && status !== "EXPIRED") {
    return { label: "Decided", className: "ent-bucket-pill" };
  }
  if (status === "EXPIRED") return { label: "Expired", className: "ent-bucket-pill" };
  if (status === "PENDING_HUMAN_APPROVAL" && card.approval_deferred) {
    return { label: "Kept for later", className: "ent-bucket-pill is-deferred" };
  }
  return {
    label: BUCKET_META[card.bucket]?.pill ?? labelFor(card.bucket),
    className: pillClass(card.bucket),
  };
}

function cardOutcome(card: TodayCard): { text: string; tone: string } | null {
  const status = approvalStatusOf(card);
  if (!status) return null;
  if (status === "APPROVED") {
    const when = card.approval_decided_at
      ? ` on ${formatDateTime(card.approval_decided_at)}`
      : "";
    return {
      tone: "is-approved",
      text: `Approved${when}. Your decision is recorded and this item will not be asked for review again. Nothing is sent by this preview.`,
    };
  }
  if (status === "REJECTED") {
    const reason = card.approval_decision_reason
      ? ` Reason: ${plainText(card.approval_decision_reason)}`
      : "";
    return {
      tone: "is-rejected",
      text: `Rejected — nothing was sent or changed, and this item will not be asked for approval again.${reason}`,
    };
  }
  if (status === "PENDING_HUMAN_APPROVAL" && card.approval_deferred) {
    return {
      tone: "is-deferred",
      text: "Kept for later — not counting as waiting for approval. Nothing has been sent or changed.",
    };
  }
  if (status !== "PENDING_HUMAN_APPROVAL") {
    return {
      tone: "is-neutral",
      text: "Closed — nothing will run. Prepare a new request if it is still needed.",
    };
  }
  return null;
}

function CardItem({
  card,
  onOpenSource,
}: {
  card: TodayCard;
  onOpenSource?: (card: TodayCard) => void;
}) {
  const title = plainCardTitle(card);
  const summary = plainCardSummary(card);
  const why = plainWhySeeing(card);
  const pill = cardPill(card);
  const outcome = cardOutcome(card);
  const status = approvalStatusOf(card);
  const pendingApproval = status === "PENDING_HUMAN_APPROVAL";
  return (
    <li
      className="enterprise-card"
      data-bucket={card.bucket}
      data-source-type={card.source_type}
      data-source-id={card.source_id}
      data-priority={card.priority}
      data-approval-status={status ?? undefined}
    >
      <div className="ent-card-top">
        <span className={pill.className}>{pill.label}</span>
        {status === "PENDING_HUMAN_APPROVAL" || !status ? (
          <span className="ent-priority">{plainPriority(card.priority)}</span>
        ) : null}
      </div>
      <h3>{title}</h3>
      <p>{summary}</p>
      {outcome ? (
        <p className={`ent-card-outcome ${outcome.tone}`} data-card-outcome>
          {outcome.text}
        </p>
      ) : null}
      <p className="enterprise-why">
        <span className="ent-why-label">Why am I seeing this?</span> {why}
      </p>
      <div className="ent-card-foot">
        <div className="ent-card-links">
          <a
            className="ent-card-link"
            href={`#/source/${encodeURIComponent(card.source_type)}/${encodeURIComponent(card.source_id)}`}
            onClick={(event) => {
              if (onOpenSource) {
                event.preventDefault();
                onOpenSource(card);
              }
            }}
          >
            {plainSourceLinkLabel(card.source_type, card)}
          </a>
          {pendingApproval && card.approval_id ? (
            <span className="enterprise-approval-ref" data-approval-id={card.approval_id}>
              {card.approval_deferred ? "Kept for later" : "Waiting for approval"}
            </span>
          ) : null}
          {card.evidence_ids.length > 0 ? (
            <span className="ent-ref-pill" data-evidence-count={card.evidence_ids.length}>
              {card.evidence_ids.length} supporting {card.evidence_ids.length === 1 ? "record" : "records"}
            </span>
          ) : null}
        </div>
        {card.due_date ? <span className="ent-due">Due {formatDate(card.due_date)}</span> : null}
      </div>
    </li>
  );
}

export function Today({
  view,
  onOpenSource,
}: {
  view: TodayViewData;
  onOpenSource?: (card: TodayCard) => void;
}) {
  if (view.empty) {
    return (
      <section className="enterprise-today is-empty" data-today-count="0">
        <div className="ent-view-head">
          <div className="ent-view-head-main">
            <div className="ent-eyebrow">Today</div>
            <h2>Today</h2>
            <p>{plainText(view.empty_message ?? "No items need your attention right now.")}</p>
          </div>
        </div>
      </section>
    );
  }

  const keys = bucketKeys(view);

  return (
    <section
      className="enterprise-today"
      data-school-id={view.school_id}
      data-today-approve-count={view.counts.APPROVE ?? 0}
    >
      <header className="ent-view-head">
        <div className="ent-view-head-main">
          <div className="ent-eyebrow">Today</div>
          <h2>Today</h2>
          <p>What needs you now, what is waiting for approval, and what can wait.</p>
        </div>
        <div className="ent-head-meta">
          <span className="ent-meta-chip">As of {formatDateTime(view.generated_at)}</span>
          <span className="ent-meta-chip">For the {plainActor(view.actor_id)}</span>
        </div>
      </header>

      <div className="enterprise-today-counts" aria-label="Summary counts">
        {keys.map((bucket) => (
          <span key={bucket} data-bucket={bucket}>
            <span className="ent-count-num">{view.counts[bucket] ?? 0}</span>
            <span>{labelFor(bucket)}</span>
          </span>
        ))}
      </div>

      {keys.map((bucket) => {
        const cards = view.cards.filter((card) => card.bucket === bucket);
        if (cards.length === 0) return null;
        const meta = BUCKET_META[bucket];
        const toneClass =
          meta?.tone === "is-coral" ? "ent-bucket-coral" : meta?.tone === "is-gold" ? "ent-bucket-gold" : "";
        return (
          <section className={`ent-bucket ${toneClass}`} key={bucket} data-today-bucket={bucket}>
            <div className="ent-bucket-head">
              <h3 className="ent-bucket-title">{labelFor(bucket)}</h3>
              <span className="ent-bucket-rule" aria-hidden="true" />
              <span className="ent-bucket-count">{cards.length}</span>
            </div>
            <ul className="enterprise-today-cards">
              {cards.map((card) => (
                <CardItem key={card.card_id} card={card} onOpenSource={onOpenSource} />
              ))}
            </ul>
          </section>
        );
      })}
    </section>
  );
}
