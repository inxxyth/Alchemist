// Day 11 — Settings → Templates.
//
// The page is a management surface, not a render surface: it lists the school's
// versions, creates a new one from markdown plus an optional sample, activates
// a version, rolls back one step, or returns to the shipped template. The API
// refuses an invalid sample by name and the page shows that sentence verbatim.
// No student data is read or written here.

import { useState, type ChangeEvent, type FormEvent } from "react";
import { api } from "../../api/client";
import { formatAsOf } from "../../lib/chat";
import {
  TEMPLATE_EMPTY,
  TEMPLATE_KINDS,
  TEMPLATE_UNAVAILABLE,
  templateActive,
  templateErrorMessage,
  templateKindLabel,
  templateRows,
  templateSampleText,
  templateSourceText,
  templateSpecFirstLine,
  templateSpecHash,
  templateVersions,
} from "../../lib/template";
import { useAsync } from "../../lib/useAsync";
import { EmptyState, ErrorState, Loading, StatusBadge } from "../Ui";

interface SampleFile {
  filename: string;
  base64: string;
}

export function TemplateSettings() {
  const [kind, setKind] = useState<string>("DOCX");
  const [nonce, setNonce] = useState(0);
  const state = useAsync(() => api.templates(), [nonce]);
  const rows = templateRows(state.data);
  const versions = templateVersions(rows, kind);
  const active = templateActive(rows, kind);

  const [name, setName] = useState("");
  const [spec, setSpec] = useState("");
  const [sample, setSample] = useState<SampleFile | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function run(action: () => Promise<unknown>, message: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
      setNotice(message);
      setNonce((value) => value + 1);
    } catch (problem) {
      setError(templateErrorMessage(problem));
    } finally {
      setBusy(false);
    }
  }

  async function readSample(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) {
      setSample(null);
      return;
    }
    const bytes = new Uint8Array(await file.arrayBuffer());
    let binary = "";
    for (let index = 0; index < bytes.length; index += 1) {
      binary += String.fromCharCode(bytes[index]);
    }
    setSample({ filename: file.name, base64: btoa(binary) });
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const cleanName = name.trim();
    await run(async () => {
      await api.createTemplate({
        kind,
        name: cleanName,
        spec_markdown: spec,
        sample_base64: sample?.base64,
        sample_filename: sample?.filename,
      });
      setName("");
      setSpec("");
      setSample(null);
    }, `Created ${templateKindLabel(kind)} version "${cleanName}". It is inactive until you activate it.`);
  }

  return (
    <section
      className="alan-template"
      data-testid="alan-template"
      aria-label="Template settings"
    >
      <div className="alan-template-head">
        <div>
          <p className="muted" data-testid="alan-template-source">
            {templateSourceText(active)} · spec {templateSpecHash(active)}
          </p>
          <p className="muted">
            Every render records the template id, version and spec hash it ran
            under. Activating a version changes the next render, never an
            existing file.
          </p>
        </div>
        <label className="alan-template-kind">
          <span>Kind</span>
          <select
            value={kind}
            data-testid="alan-template-kind"
            onChange={(event) => setKind(event.target.value)}
          >
            {TEMPLATE_KINDS.map((item) => (
              <option key={item} value={item}>
                {templateKindLabel(item)}
              </option>
            ))}
          </select>
        </label>
      </div>

      {state.loading ? (
        <Loading label="Loading school templates…" />
      ) : state.error ? (
        <ErrorState
          error={state.error}
          onRetry={() => setNonce((value) => value + 1)}
        />
      ) : versions.length === 0 ? (
        <EmptyState
          title={TEMPLATE_EMPTY}
          detail="Create the first version below; it starts inactive until you activate it."
        />
      ) : (
        <div className="table-wrap">
          <table>
            <caption>{templateKindLabel(kind)} versions</caption>
            <thead>
              <tr>
                <th scope="col">Version</th>
                <th scope="col">Name</th>
                <th scope="col">Status</th>
                <th scope="col">Spec hash</th>
                <th scope="col">Sample</th>
                <th scope="col">Created</th>
                <th scope="col">Action</th>
              </tr>
            </thead>
            <tbody>
              {versions.map((row) => (
                <tr key={row.template_id} data-testid="alan-template-row">
                  <td>v{row.version}</td>
                  <td>
                    <strong>{row.name}</strong>
                    <div className="muted">{templateSpecFirstLine(row)}</div>
                  </td>
                  <td>
                    {row.is_active ? (
                      <StatusBadge tone="good">Active</StatusBadge>
                    ) : (
                      <StatusBadge tone="neutral">Inactive</StatusBadge>
                    )}
                  </td>
                  <td>
                    <code>{templateSpecHash(row)}</code>
                  </td>
                  <td>{templateSampleText(row)}</td>
                  <td>{row.created_at ? formatAsOf(row.created_at) : "—"}</td>
                  <td>
                    <button
                      type="button"
                      className="btn btn-ghost"
                      data-testid="alan-template-activate"
                      disabled={busy || row.is_active}
                      onClick={() =>
                        void run(
                          () => api.activateTemplate(kind, row.version),
                          `Activated v${row.version}.`,
                        )
                      }
                    >
                      Activate
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="alan-template-actions">
        <button
          type="button"
          className="btn btn-ghost"
          data-testid="alan-template-rollback"
          disabled={busy || !active}
          onClick={() =>
            void run(
              () => api.rollbackTemplate(kind),
              "Rolled back one version.",
            )
          }
        >
          Roll back
        </button>
        <button
          type="button"
          className="btn btn-ghost"
          data-testid="alan-template-reset"
          disabled={busy || !active}
          onClick={() =>
            void run(
              () => api.resetTemplate(kind),
              "Using the shipped template.",
            )
          }
        >
          Use shipped template
        </button>
      </div>

      <form className="card alan-card alan-template-form" onSubmit={create}>
        <h2>Create a version</h2>
        <label>
          <span>Name</span>
          <input
            value={name}
            data-testid="alan-template-name"
            maxLength={128}
            required
            onChange={(event) => setName(event.target.value)}
          />
        </label>
        <label>
          <span>Spec markdown</span>
          <textarea
            value={spec}
            data-testid="alan-template-spec"
            rows={8}
            required
            onChange={(event) => setSpec(event.target.value)}
          />
        </label>
        <label>
          <span>Sample file (optional)</span>
          <input
            type="file"
            data-testid="alan-template-sample"
            accept=".docx,.xlsx,.pptx,.pdf"
            onChange={(event) => void readSample(event)}
          />
          {sample ? (
            <span className="muted" data-testid="alan-template-sample-name">
              Sample: {sample.filename}
            </span>
          ) : null}
        </label>
        <p className="muted">
          A sample is refused by name for a macro, an external link, a wrong
          extension or a file over 10 MB. An accepted sample is stored under its
          SHA-256 and its hash becomes part of the spec hash.
        </p>
        <button
          type="submit"
          className="btn"
          data-testid="alan-template-create"
          disabled={busy || !name.trim() || !spec.trim()}
        >
          Create version
        </button>
      </form>

      {notice ? (
        <p className="muted" data-testid="alan-template-notice" role="status">
          {notice}
        </p>
      ) : null}
      {error ? (
        <p
          className="alan-template-error"
          data-testid="alan-template-error"
          role="alert"
        >
          {error || TEMPLATE_UNAVAILABLE}
        </p>
      ) : null}
    </section>
  );
}
