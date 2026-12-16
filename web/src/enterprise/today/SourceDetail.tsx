import {
  formatDate,
  formatDateTime,
  plainAutonomy,
  plainCardSummary,
  plainCardTitle,
  plainDestination,
  plainPriority,
  plainRole,
  plainSourceLinkLabel,
  plainText,
  plainWhySeeing,
} from "../plain";
import type { ActionProposal, TodayCard } from "../types";

function sectionFromCard(card: TodayCard): string | null {
  const haystack = `${card.title} ${card.source_id}`;
  const match = haystack.match(/\b([0-9]{1,2}[A-Za-z])\b/);
  return match ? match[1].toUpperCase() : null;
}

export function SourceDetail({
  card,
  action,
  onBack,
  onOpenReview,
  onInvestigate,
}: {
  card: TodayCard;
  action?: ActionProposal;
  onBack: () => void;
  onOpenReview?: () => void;
  onInvestigate?: (question: string) => void;
}) {
  const title = plainCardTitle(card);
  const summary = plainCardSummary(card);
  const why = plainWhySeeing(card);
  const section = sectionFromCard(card);
  const isApproval = card.source_type === "approval" || Boolean(card.approval_id);
  const isStudent = card.source_type === "student_attendance_ladder";

  const investigateQuestion = section
    ? `Why did attendance change in Section ${section}?`
    : "Why did attendance change?";

  return (
    <section className="ent-detail" data-detail-type={card.source_type}>
      <button type="button" className="ent-detail-back" onClick={onBack}>
        ← Back to Today
      </button>

      <article className="ent-detail-card">
        <div className="ent-detail-top">
          <span className="ent-source-kind">
            {isApproval ? "Approval" : isStudent ? "Student record" : "Follow-up"}
          </span>
          <span className="ent-priority">{plainPriority(card.priority)}</span>
        </div>
        <h2>{title}</h2>
        <p className="ent-detail-summary">{summary}</p>
        <p className="enterprise-why">
          <span className="ent-why-label">Why am I seeing this?</span> {why}
        </p>

        {isApproval && action ? (
          <div className="ent-detail-section">
            <h3>What this action would do</h3>
            <p>{plainText(action.rationale)}</p>
            <dl className="ent-detail-meta">
              <dt>Owner</dt>
              <dd>{plainRole(action.owner_role)}</dd>
              <dt>Time needed</dt>
              <dd>{action.effort}</dd>
              <dt>Where it goes</dt>
              <dd>{plainDestination(action.destination)}</dd>
              <dt>What happens</dt>
              <dd>{plainText(action.expected_effect)}</dd>
              <dt>How far Alan can act</dt>
              <dd>{plainAutonomy(action.autonomy_level)}</dd>
            </dl>
            <p className="ent-gate-note">
              Nothing has been sent or changed. In the live app, a named member of staff with
              authority must approve or reject this action before anything happens. This preview is
              read-only.
            </p>
          </div>
        ) : null}

        {isStudent ? (
          <div className="ent-detail-section">
            <h3>What this means</h3>
            <p>
              This record is flagged from the attendance rules for the current term. An attendance
              officer checks the record before any notice is prepared, and a named person must
              approve anything that goes out.
            </p>
            {section ? (
              <p>
                You can see the bigger picture for Section {section} in the attendance
                investigation.
              </p>
            ) : null}
          </div>
        ) : null}

        {!isApproval && !isStudent ? (
          <div className="ent-detail-section">
            <h3>Follow-up details</h3>
            <p>
              You are assigned to review this follow-up
              {card.due_date ? ` by ${formatDate(card.due_date)}` : ""}. It came from the attendance
              review and stays linked to the same evidence.
            </p>
            <dl className="ent-detail-meta">
              <dt>Due</dt>
              <dd>{formatDate(card.due_date)}</dd>
              <dt>Same as of</dt>
              <dd>{formatDateTime(card.created_at)}</dd>
              <dt>Source</dt>
              <dd>{plainSourceLinkLabel(card.source_type)}</dd>
            </dl>
          </div>
        ) : null}

        <div className="ent-detail-actions">
          {onOpenReview ? (
            <button type="button" className="ent-secondary-btn" onClick={onOpenReview}>
              Open the attendance review
            </button>
          ) : null}
          {onInvestigate ? (
            <button
              type="button"
              className="ent-primary-btn"
              onClick={() => onInvestigate(investigateQuestion)}
            >
              Start an investigation
            </button>
          ) : null}
        </div>
      </article>
    </section>
  );
}
