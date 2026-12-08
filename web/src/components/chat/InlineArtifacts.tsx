// Files rendered by the answer that just completed.
//
// The registry list is read-only and school-scoped; the component keeps the
// rows whose ``run_id`` matches this answer and offers the existing download
// route. It never renders a local filesystem path.

import { useEffect, useState } from "react";
import { api, apiUrl } from "../../api/client";
import {
  artifactCountLabel,
  artifactRows,
  formatBytes,
} from "../../lib/artifact";
import { useAsync } from "../../lib/useAsync";
import { useLocale } from "../LocaleProvider";
import { ArtifactSidePanel } from "../plugin/ArtifactSidePanel";

export function InlineArtifacts({ runId }: { runId?: string | null }) {
  const { locale, t } = useLocale();
  const [previewId, setPreviewId] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);
  const [autoOpened, setAutoOpened] = useState<string | null>(null);
  const state = useAsync(
    () => (runId ? api.chatArtifacts(100) : Promise.resolve(null)),
    [runId, nonce],
  );
  const rows = artifactRows(state.data).filter(
    (artifact) => !!runId && artifact.run_id === runId,
  );
  // The finished document should take the stage by itself, like a generated
  // file in a chat workspace. A person can still close it and reopen from the
  // list; auto-open happens once per run, not on every poll.
  useEffect(() => {
    if (!runId || rows.length === 0 || autoOpened === runId) return;
    setAutoOpened(runId);
    setPreviewId(rows[0].artifact_id);
  }, [runId, rows, autoOpened]);
  if (!runId) return null;
  const hasList = !state.loading && !state.error && rows.length > 0;
  if (!hasList && !previewId) return null;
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
            {artifact.available ? (
              <span className="artifact-inline-actions">
                <button
                  type="button"
                  className="btn btn-ghost"
                  onClick={() => setPreviewId(artifact.artifact_id)}
                >
                  Preview
                </button>
                <a
                  className="btn btn-ghost"
                  href={apiUrl(artifact.download_path)}
                  download
                >
                  {t("artifactsOpen")}
                </a>
              </span>
            ) : (
              <span className="badge badge-warning">File missing</span>
            )}
          </li>
        ))}
      </ul>
      <ArtifactSidePanel
        artifactId={previewId}
        onClose={() => setPreviewId(null)}
        onEdited={() => setNonce((value) => value + 1)}
      />
    </section>
  );
}
