// Day 10 artifact viewer.
//
// One artifact at a time: kind, filename, bytes, short SHA-256, the real
// page/slide/sheet count from the API's reopen, citations, as-of, spec hash and
// an open/download link. The list is the caller's school, newest first.
// Nothing here sends, approves or executes; the link is a GET by artifact id.

import { useState } from "react";
import { api, apiUrl } from "../../api/client";
import { formatAsOf } from "../../lib/chat";
import {
  artifactAvailabilityText,
  artifactCitations,
  artifactCountLabel,
  artifactRows,
  artifactSafetyText,
  formatBytes,
  shortSha,
  type ArtifactSummary,
} from "../../lib/artifact";
import { useAsync } from "../../lib/useAsync";
import { useLocale } from "../LocaleProvider";
import { EmptyState, ErrorState, Loading, Token } from "../Ui";
import { ArtifactSidePanel } from "./ArtifactSidePanel";

function ArtifactDetail({
  artifact,
  onPreview,
}: {
  artifact: ArtifactSummary;
  onPreview: (artifactId: string) => void;
}) {
  const { locale, t } = useLocale();
  const citations = artifactCitations(artifact);
  return (
    <article
      className="card alan-card alan-artifact-detail"
      data-testid="alan-artifact-detail"
      aria-labelledby="alan-artifact-title"
    >
      <div className="alan-artifact-head">
        <h2 id="alan-artifact-title">{artifact.filename}</h2>
        <span className="badge badge-neutral">{artifact.kind}</span>
      </div>
      <p className="muted" data-testid="alan-artifact-counts">
        {artifactCountLabel(artifact, locale)} · {formatBytes(artifact.bytes)} ·{" "}
        {artifact.available ? t("artifactReady") : t("artifactMissing")}
      </p>

      <dl className="alan-artifact-meta">
        <div>
          <dt>SHA-256</dt>
          <dd>
            <Token testId="alan-artifact-sha" label="artifact SHA-256">{shortSha(artifact.sha256)}</Token>
          </dd>
        </div>
        <div>
          <dt>{t("artifactSpecHash")}</dt>
          <dd>
            <Token label="spec hash">{shortSha(artifact.spec_hash)}</Token>
          </dd>
        </div>
        <div>
          <dt>{t("asOfLabel")}</dt>
          <dd>{artifact.as_of ? formatAsOf(artifact.as_of) : "—"}</dd>
        </div>
        <div>
          <dt>{t("artifactRun")}</dt>
          <dd>{artifact.run_id ?? "—"}</dd>
        </div>
      </dl>

      <h3>{t("artifactCitations")}</h3>
      {citations.length > 0 ? (
        <ul className="alan-artifact-citations" aria-label={t("artifactCitations")}>
          {citations.map((citation, index) => (
            <li key={`${citation}-${index}`} data-testid="alan-artifact-citation">
              {citation}
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">{t("artifactNoCitation")}</p>
      )}

      <p className="muted">{artifactSafetyText(artifact, locale)}</p>
      {artifact.footer ? (
        <p className="muted alan-artifact-footer">{artifact.footer}</p>
      ) : null}
      <p className="muted">{artifactAvailabilityText(artifact, locale)}</p>

      {artifact.available ? (
        <div className="artifact-detail-actions">
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => onPreview(artifact.artifact_id)}
          >
            Preview and edit
          </button>
          <a
            className="btn btn-ghost"
            href={apiUrl(artifact.download_path)}
            download
            data-testid="alan-artifact-download"
          >
            {t("artifactOpen")}
          </a>
        </div>
      ) : (
        <p className="muted">The registry row exists, but the file is missing from this workspace.</p>
      )}
    </article>
  );
}

export function ArtifactViewer() {
  const { locale, t } = useLocale();
  const [nonce, setNonce] = useState(0);
  const state = useAsync(() => api.chatArtifacts(), [nonce]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [previewId, setPreviewId] = useState<string | null>(null);
  const rows = artifactRows(state.data);
  const selected =
    rows.find((row) => row.artifact_id === selectedId) ?? rows[0] ?? null;

  return (
    <section
      className="alan-artifact"
      data-testid="alan-artifact"
      aria-label={t("artifactViewerAria")}
    >
      <div className="alan-artifact-header">
        <p className="muted">{t("artifactHeaderNote")}</p>
        <button
          type="button"
          className="btn btn-ghost"
          onClick={() => setNonce((value) => value + 1)}
        >
          {t("refresh")}
        </button>
      </div>

      {state.loading ? (
        <Loading label={t("loadingArtifacts")} />
      ) : state.error ? (
        <ErrorState
          error={state.error}
          onRetry={() => setNonce((value) => value + 1)}
        />
      ) : rows.length === 0 ? (
        <EmptyState
          title={t("artifactEmpty")}
          detail={t("artifactEmptyDetail")}
        />
      ) : (
        <div className="alan-artifact-grid">
          <nav className="card alan-card" aria-label={t("artifactListAria")}>
            <ul className="alan-artifact-list">
              {rows.map((row) => (
                <li key={row.artifact_id}>
                  <button
                    type="button"
                    className={`alan-artifact-row${
                      selected?.artifact_id === row.artifact_id ? " active" : ""
                    }`}
                    aria-pressed={selected?.artifact_id === row.artifact_id}
                    data-testid="alan-artifact-row"
                    onClick={() => setSelectedId(row.artifact_id)}
                  >
                    <strong>{row.filename}</strong>
                    <span className="muted">
                      {row.kind} · {artifactCountLabel(row, locale)} ·{" "}
                      {formatBytes(row.bytes)}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </nav>
          {selected ? (
            <ArtifactDetail
              artifact={selected}
              onPreview={setPreviewId}
            />
          ) : null}
        </div>
      )}
      <ArtifactSidePanel
        artifactId={previewId}
        onClose={() => setPreviewId(null)}
        onEdited={(artifact) => {
          setSelectedId(artifact.artifact_id);
          setNonce((value) => value + 1);
        }}
      />
    </section>
  );
}
