// Files rendered by the answer that just completed.
//
// The registry list is read-only and school-scoped; the component keeps the
// rows whose ``run_id`` matches this answer and offers the existing download
// route. It never renders a local filesystem path.

import { api, apiUrl } from "../../api/client";
import {
  artifactCountLabel,
  artifactRows,
  formatBytes,
} from "../../lib/artifact";
import { useAsync } from "../../lib/useAsync";
import { useLocale } from "../LocaleProvider";

export function InlineArtifacts({ runId }: { runId?: string | null }) {
  const { locale, t } = useLocale();
  const state = useAsync(
    () => (runId ? api.chatArtifacts(100) : Promise.resolve(null)),
    [runId],
  );
  const rows = artifactRows(state.data).filter(
    (artifact) => !!runId && artifact.run_id === runId,
  );
  if (!runId || state.loading || state.error || rows.length === 0) return null;
  return (
    <section
      className="alan-inline-artifacts"
      data-testid="alan-inline-artifacts"
      aria-label={t("artifactsHeading")}
    >
      <h3>{t("artifactsHeading")}</h3>
      <ul>
        {rows.map((artifact) => (
          <li key={artifact.artifact_id}>
            <span className="alan-inline-artifact-name">
              <strong>{artifact.filename}</strong>
              <span className="badge badge-neutral">{artifact.kind}</span>
            </span>
            <span className="muted">
              {artifactCountLabel(artifact, locale)} ·{" "}
              {formatBytes(artifact.bytes)}
            </span>
            <a
              className="btn btn-ghost"
              href={apiUrl(artifact.download_path)}
              download
            >
              {t("artifactsOpen")}
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
}
