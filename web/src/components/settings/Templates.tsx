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
  TEMPLATE_KINDS,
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
import { useLocale } from "../LocaleProvider";
import { EmptyState, ErrorState, Loading, StatusBadge, Token } from "../Ui";

interface SampleFile {
  filename: string;
  base64: string;
}

export function TemplateSettings() {
  const { locale, t } = useLocale();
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
    }, t("templateCreated", {
      kind: templateKindLabel(kind, locale),
      name: cleanName,
    }));
  }

  return (
    <section
      className="alan-template"
      data-testid="alan-template"
      aria-label={t("templateSettingsAria")}
    >
      <div className="alan-template-head">
        <div>
          <p className="muted" data-testid="alan-template-source">
            {templateSourceText(active, locale)} ·{" "}
            {t("templateSha", { hash: templateSpecHash(active) })}
          </p>
          <p className="muted">
            {t("templateRenderNote")}
          </p>
        </div>
        <label className="alan-template-kind">
          <span>{t("templateKind")}</span>
          <select
            value={kind}
            data-testid="alan-template-kind"
            onChange={(event) => setKind(event.target.value)}
          >
            {TEMPLATE_KINDS.map((item) => (
              <option key={item} value={item}>
                {templateKindLabel(item, locale)}
              </option>
            ))}
          </select>
        </label>
      </div>

      {state.loading ? (
        <Loading label={t("templateLoading")} />
      ) : state.error ? (
        <ErrorState
          error={state.error}
          onRetry={() => setNonce((value) => value + 1)}
        />
      ) : versions.length === 0 ? (
        <EmptyState
          title={t("templateEmpty")}
          detail={t("templateEmptyDetail")}
        />
      ) : (
        <div className="table-wrap">
          <table>
            <caption>{t("templateVersions", { kind: templateKindLabel(kind, locale) })}</caption>
            <thead>
              <tr>
                <th scope="col">{t("templateColVersion")}</th>
                <th scope="col">{t("templateColName")}</th>
                <th scope="col">{t("templateColStatus")}</th>
                <th scope="col">{t("templateColSpec")}</th>
                <th scope="col">{t("templateColSample")}</th>
                <th scope="col">{t("templateColCreated")}</th>
                <th scope="col">{t("templateColAction")}</th>
              </tr>
            </thead>
            <tbody>
              {versions.map((row) => (
                <tr key={row.template_id} data-testid="alan-template-row">
                  <td>{t("templateVersionShort", { version: row.version })}</td>
                  <td>
                    <strong>{row.name}</strong>
                    <div className="muted">{templateSpecFirstLine(row, locale)}</div>
                  </td>
                  <td>
                    {row.is_active ? (
                      <StatusBadge tone="good">{t("templateActive")}</StatusBadge>
                    ) : (
                      <StatusBadge tone="neutral">{t("templateInactive")}</StatusBadge>
                    )}
                  </td>
                  <td>
                    <Token label="template spec hash">{templateSpecHash(row)}</Token>
                  </td>
                  <td>{templateSampleText(row, locale)}</td>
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
                          t("templateActivated", { version: row.version }),
                        )
                      }
                    >
                      {t("templateActivate")}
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
              t("templateRolledBack"),
            )
          }
        >
          {t("templateRollback")}
        </button>
        <button
          type="button"
          className="btn btn-ghost"
          data-testid="alan-template-reset"
          disabled={busy || !active}
          onClick={() =>
            void run(
              () => api.resetTemplate(kind),
              t("templateReset"),
            )
          }
        >
          {t("templateUseShipped")}
        </button>
      </div>

      <form className="card alan-card alan-template-form" onSubmit={create}>
        <h2>{t("templateCreateTitle")}</h2>
        <label>
          <span>{t("templateName")}</span>
          <input
            value={name}
            data-testid="alan-template-name"
            maxLength={128}
            required
            onChange={(event) => setName(event.target.value)}
          />
        </label>
        <label>
          <span>{t("templateSpec")}</span>
          <textarea
            value={spec}
            data-testid="alan-template-spec"
            rows={8}
            required
            onChange={(event) => setSpec(event.target.value)}
          />
        </label>
        <label>
          <span>{t("templateSample")}</span>
          <input
            type="file"
            data-testid="alan-template-sample"
            accept=".docx,.xlsx,.pptx,.pdf"
            onChange={(event) => void readSample(event)}
          />
          {sample ? (
            <span className="muted" data-testid="alan-template-sample-name">
              {t("templateSampleLabel", { filename: sample.filename })}
            </span>
          ) : null}
        </label>
        <p className="muted">{t("templateSampleNote")}</p>
        <button
          type="submit"
          className="btn"
          data-testid="alan-template-create"
          disabled={busy || !name.trim() || !spec.trim()}
        >
          {t("templateCreate")}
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
          {error || t("templateUnavailable")}
        </p>
      ) : null}
    </section>
  );
}
