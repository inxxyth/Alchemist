import { useEffect, useState } from "react";
import { api, apiUrl } from "../../api/client";
import type {
  ArtifactPage,
  ArtifactPreview,
  ArtifactSummary,
} from "../../lib/artifact";
import { ErrorState, Loading, StatusBadge } from "../Ui";

interface Props {
  artifactId: string | null;
  onClose: () => void;
  onEdited?: (artifact: ArtifactSummary) => void;
}

export function ArtifactSidePanel({ artifactId, onClose, onEdited }: Props) {
  const [activeId, setActiveId] = useState<string | null>(artifactId);
  const [find, setFind] = useState("");
  const [replace, setReplace] = useState("");
  const [saving, setSaving] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);
  const [edited, setEdited] = useState<ArtifactSummary | null>(null);
  const [replacements, setReplacements] = useState(0);
  const [preview, setPreview] = useState<ArtifactPreview | null>(null);
  const [pages, setPages] = useState<ArtifactPage[]>([]);
  const [pagesError, setPagesError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    setActiveId(artifactId);
    setFind("");
    setReplace("");
    setEdited(null);
    setEditError(null);
    setReplacements(0);
  }, [artifactId]);

  useEffect(() => {
    // The panel is a workspace split, not a modal: reserve its width so the
    // conversation stays readable instead of hiding behind the document.
    document.body.classList.toggle("artifact-open", Boolean(artifactId));
    return () => document.body.classList.remove("artifact-open");
  }, [artifactId]);

  useEffect(() => {
    if (!artifactId) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [artifactId, onClose]);

  useEffect(() => {
    if (!activeId) {
      setPages([]);
      setPagesError(null);
      return;
    }
    let live = true;
    setPages([]);
    setPagesError(null);
    api.chatArtifactPages(activeId)
      .then((data) => {
        if (live) setPages(data.pages ?? []);
      })
      .catch((problem) => {
        if (live) setPagesError(problem);
      });
    return () => {
      live = false;
    };
  }, [activeId, nonce]);

  useEffect(() => {
    if (!activeId) {
      setPreview(null);
      setError(null);
      setLoading(false);
      return;
    }
    let live = true;
    setLoading(true);
    setError(null);
    api.chatArtifactPreview(activeId)
      .then((data) => {
        if (live) setPreview(data);
      })
      .catch((problem) => {
        if (live) setError(problem);
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, [activeId, nonce]);

  async function submitEdit(event: React.FormEvent) {
    event.preventDefault();
    if (!activeId || !find.trim()) return;
    setSaving(true);
    setEditError(null);
    try {
      const result = await api.chatArtifactEdit(activeId, [
        { find, replace },
      ]);
      setEdited(result.artifact);
      setReplacements(result.replacements);
      setActiveId(result.artifact.artifact_id);
      setFind("");
      setReplace("");
      onEdited?.(result.artifact);
    } catch (problem) {
      setEditError(problem instanceof Error ? problem.message : String(problem));
    } finally {
      setSaving(false);
    }
  }

  if (!artifactId) return null;
  const downloadId = edited?.artifact_id ?? activeId;

  return (
    <div
      className="artifact-panel-backdrop"
      role="presentation"
      onClick={onClose}
      data-testid="artifact-panel-backdrop"
    >
      <aside
        className="artifact-panel"
        role="dialog"
        aria-label="Document preview"
        onClick={(event) => event.stopPropagation()}
        data-testid="artifact-panel"
      >
        <header className="artifact-panel-head">
          <div>
            <p className="artifact-panel-eyebrow">Document</p>
            <h2>{preview?.filename ?? edited?.filename ?? "Artifact"}</h2>
            {preview ? (
              <p className="muted artifact-panel-sub">
                <StatusBadge tone="neutral">{preview.kind}</StatusBadge>{" "}
                {pages.length > 0
                  ? `${pages.length} page${pages.length === 1 ? "" : "s"}`
                  : "Rendered preview"}
              </p>
            ) : null}
          </div>
          <button
            type="button"
            className="btn btn-ghost"
            onClick={onClose}
            aria-label="Close preview"
          >
            ×
          </button>
        </header>

        {loading ? <Loading label="Opening the file…" /> : null}
        {error ? (
          <ErrorState error={error} onRetry={() => setNonce((value) => value + 1)} />
        ) : null}

        {preview ? (
          <>
            <div className="artifact-panel-body artifact-panel-body-pdf" data-testid="artifact-panel-body">
              {pages.length > 0 ? (
                <div className="artifact-pages" data-testid="artifact-pages">
                  {pages.map((page) => (
                    <img
                      key={page.page}
                      className="artifact-page-image"
                      src={apiUrl(page.url)}
                      alt={`${preview.filename}, page ${page.page}`}
                      loading={page.page === 1 ? "eager" : "lazy"}
                    />
                  ))}
                </div>
              ) : pagesError ? (
                <iframe
                  className="artifact-pdf-frame"
                  title={preview.filename}
                  src={apiUrl(`/api/v1/chat/artifacts/${activeId}/render.pdf`)}
                />
              ) : (
                <div className="artifact-pages-loading">
                  <Loading label="Rendering the page…" />
                </div>
              )}
            </div>

            <footer className="artifact-panel-foot">
              <div className="artifact-panel-actions">
                <a
                  className="btn btn-primary"
                  href={apiUrl(`/api/v1/chat/artifacts/${downloadId}`)}
                  download
                >
                  Download
                </a>
                {edited ? (
                  <span className="artifact-panel-success" role="status">
                    New version saved · {replacements} replacement(s)
                  </span>
                ) : null}
              </div>

              {preview.editable ? (
                <form className="artifact-panel-edit" onSubmit={submitEdit}>
                  <p className="artifact-panel-edit-title">Scoped edit</p>
                  <p className="muted">
                    Find and replace exact text. This creates a new copy; the
                    original and its evidence stay unchanged.
                  </p>
                  <label>
                    Find
                    <input
                      value={find}
                      onChange={(event) => setFind(event.target.value)}
                      placeholder="Exact text in the file"
                      maxLength={200}
                    />
                  </label>
                  <label>
                    Replace with
                    <input
                      value={replace}
                      onChange={(event) => setReplace(event.target.value)}
                      placeholder="New text"
                      maxLength={500}
                    />
                  </label>
                  <button
                    type="submit"
                    className="btn btn-primary"
                    disabled={saving || !find.trim()}
                  >
                    {saving ? "Creating copy…" : "Create edited copy"}
                  </button>
                  {editError ? (
                    <p className="artifact-panel-error" role="alert">
                      {editError}
                    </p>
                  ) : null}
                </form>
              ) : (
                <p className="muted">{preview.note}</p>
              )}
            </footer>
          </>
        ) : null}
      </aside>
    </div>
  );
}
