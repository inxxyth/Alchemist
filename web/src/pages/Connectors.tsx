// `/connectors` — Day 14 settings page for the authenticated person's own
// Gmail and Google Calendar.  The page connects/revokes account pointers; it
// never sends, drafts or approves.
import { PageHeader } from "../components/Ui";
import { useLocale } from "../components/LocaleProvider";
import { ConnectorSettings } from "../components/settings/Connectors";

export function Connectors() {
  const { t } = useLocale();
  return (
    <>
      <PageHeader
        title={t("connectors")}
        subtitle={t("connectorsSubtitle")}
      />
      <ConnectorSettings />
    </>
  );
}
