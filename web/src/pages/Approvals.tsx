// `/approvals` — the approvals inbox. Everything Alan has prepared and is
// waiting for a named human to decide, in plain language. Deciding here runs
// through the same approval gate as everywhere else; nothing is sent by
// opening or reading this page.
import { PageHeader } from "../components/Ui";
import { useLocale } from "../components/LocaleProvider";
import { ApprovalsInbox } from "../components/ApprovalsInbox";

export function Approvals() {
  const { t } = useLocale();
  return (
    <>
      <PageHeader
        title={t("approvals")}
        subtitle={t("approvalsSubtitle")}
      />
      <ApprovalsInbox />
    </>
  );
}
