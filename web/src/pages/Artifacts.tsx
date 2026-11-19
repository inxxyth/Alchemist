// `/artifacts` — the Day 10 Workbench page. It reuses the same read-only
// registry the plugin exposes; the page is a viewer, never an editor.
import { PageHeader } from "../components/Ui";
import { useLocale } from "../components/LocaleProvider";
import { ArtifactViewer } from "../components/plugin/ArtifactViewer";

export function Artifacts() {
  const { t } = useLocale();
  return (
    <>
      <PageHeader
        title={t("artifacts")}
        subtitle={t("artifactsSubtitle")}
      />
      <ArtifactViewer />
    </>
  );
}
