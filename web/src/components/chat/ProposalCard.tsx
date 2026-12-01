// An approval card inside the transcript.
//
// Alan can propose; only a named human can approve. The card shows the action
// id and links to the existing approval inbox — it deliberately has no approve,
// reject, send or execute control.

import { Link } from "react-router-dom";
import type { ChatMessage, ChatRun } from "../../lib/chat";
import { useLocale } from "../LocaleProvider";

export function ProposalCard({
  run,
  answer,
}: {
  run: ChatRun | null | undefined;
  answer: ChatMessage | null | undefined;
}) {
  const { t } = useLocale();
  if (run?.status !== "AWAITING_HUMAN" || !answer) return null;
  const pill = answer.evidence.find((item) => item.kind === "approval");
  if (!pill) return null;
  const actionId = pill.action_id ?? pill.id;
  return (
    <section
      className="alan-proposal"
      data-testid="alan-proposal"
      aria-label={t("proposalHeading")}
    >
      <h3>{t("proposalHeading")}</h3>
      <p>{t("proposalBody")}</p>
      {actionId ? (
        <p className="alan-proposal-action">
          <code>{t("proposalAction", { id: actionId })}</code>
        </p>
      ) : null}
      <Link className="btn btn-ghost" to="/approvals">
        {t("proposalLink")}
      </Link>
    </section>
  );
}
