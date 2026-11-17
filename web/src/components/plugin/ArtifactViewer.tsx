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
  ARTIFACT_EMPTY,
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
import { EmptyState, ErrorState, Loading } from "../Ui";

function ArtifactDetail({ artifact }: { artifact: ArtifactSummary }) {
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
        {artifactCountLabel(artifact)} · {formatBytes(artifact.bytes)} ·{" "}
        {artifact.available ? "Ready" : "File missing"}
      </p>

      <dl className="alan-artifact-meta">
        <div>
          <dt>SHA-256</dt>
          <dd>
            <code data-testid="alan-artifact-sha">{shortSha(artifact.sha256)}</code>
          </dd>
        </div>
        <div>
          <dt>Spec hash</dt>
          <dd>
            <code>{shortSha(artifact.spec_hash)}</code>
          </dd>
        </div>
        <div>
          <dt>As of</dt>
          <dd>{artifact.as_of ? formatAsOf(artifact.as_of) : "—"}</dd>
        </div>
        <div>
          <dt>Run</dt>
          <dd>{artifact.run_id ?? "—"}</dd>
        </div>
      </dl>

      <h3>Citations</h3>
      {citations.length > 0 ? (
        <ul className="alan-artifact-citations" aria-label="Artifact citations">
          {citations.map((citation, index) => (
            <li key={`${citation}-${index}`} data-testid="alan-artifact-citation">
              {citation}
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">No citation was recorded for this file.</p>
      )}

      <p className="muted">{artifactSafetyText(artifact)}</p>
      {artifact.footer ? (
        <p className="muted alan-artifact-footer">{artifact.footer}</p>
      ) : null}
      <p className="muted">{artifactAvailabilityText(artifact)}</p>

      <a
        className="btn btn-ghost"
        href={apiUrl(artifact.download_path)}
        download
        data-testid="alan-artifact-download"
      >
        Open / download
      </a>
    </article>
  );
}

export function ArtifactViewer() {
  const [nonce, setNonce] = useState(0);
  const state = useAsync(() => api.chatArtifacts(), [nonce]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const rows = artifactRows(state.data);
  const selected =
    rows.find((row) => row.artifact_id === selectedId) ?? rows[0] ?? null;

  return (
    <section
      className="alan-artifact"
      data-testid="alan-artifact"
      aria-label="Artifact viewer"
    >
      <div className="alan-artifact-header">
        <p className="muted">
          Counts are a reopen of the file, not a stored guess. Every download is
          by artifact id and scoped to your school.
        </p>
        <button
          type="button"
          className="btn btn-ghost"
          onClick={() => setNonce((value) => value + 1)}
        >
          Refresh
        </button>
      </div>

      {state.loading ? (
        <Loading label="Loading artifacts…" />
      ) : state.error ? (
        <ErrorState
          error={state.error}
          onRetry={() => setNonce((value) => value + 1)}
        />
      ) : rows.length === 0 ? (
        <EmptyState
          title={ARTIFACT_EMPTY}
          detail="Nothing is staged and nothing is sent."
        />
      ) : (
        <div className="alan-artifact-grid">
          <nav className="card alan-card" aria-label="Artifact list">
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
                      {row.kind} · {artifactCountLabel(row)} ·{" "}
                      {formatBytes(row.bytes)}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </nav>
          {selected ? <ArtifactDetail artifact={selected} /> : null}
        </div>
      )}
    </section>
  );
}
