// `/templates` — the Day 11 Settings → Templates page.
import { PageHeader } from "../components/Ui";
import { TemplateSettings } from "../components/settings/Templates";

export function Templates() {
  return (
    <>
      <PageHeader
        title="Templates"
        subtitle="School-owned artifact contracts: upload a sample, version the markdown, activate or roll back."
      />
      <TemplateSettings />
    </>
  );
}
