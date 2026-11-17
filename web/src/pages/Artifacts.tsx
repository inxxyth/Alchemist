// `/artifacts` — the Day 10 Workbench page. It reuses the same read-only
// registry the plugin exposes; the page is a viewer, never an editor.
import { PageHeader } from "../components/Ui";
import { ArtifactViewer } from "../components/plugin/ArtifactViewer";

export function Artifacts() {
  return (
    <>
      <PageHeader
        title="Artifacts"
        subtitle="Every rendered file, with real counts, citations and a school-scoped download."
      />
      <ArtifactViewer />
    </>
  );
}
