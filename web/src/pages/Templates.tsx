// `/templates` — the Day 11 Settings → Templates page.
import { PageHeader } from "../components/Ui";
import { useLocale } from "../components/LocaleProvider";
import { TemplateSettings } from "../components/settings/Templates";

export function Templates() {
  const { t } = useLocale();
  return (
    <>
      <PageHeader
        title={t("templates")}
        subtitle={t("templatesSubtitle")}
      />
      <TemplateSettings />
    </>
  );
}
