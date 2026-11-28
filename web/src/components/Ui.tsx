import { Fragment, type ReactNode } from "react";
import type { Tone } from "../api/types";
import { useUiMode } from "./UiModeProvider";

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="state state-loading" role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      {label}
    </div>
  );
}

export function ErrorState({
  error,
  onRetry,
}: {
  error: unknown;
  onRetry?: () => void;
}) {
  const message = error instanceof Error ? error.message : String(error);
  return (
    <div className="state state-error" role="alert">
      <strong>Request failed.</strong>
      <span>{message}</span>
      {onRetry ? (
        <button type="button" className="btn btn-ghost" onClick={onRetry}>
          Retry
        </button>
      ) : null}
    </div>
  );
}

export function EmptyState({ title, detail }: { title: string; detail?: string }) {
  return (
    <div className="state state-empty">
      <strong>{title}</strong>
      {detail ? <span>{detail}</span> : null}
    </div>
  );
}

export function StatusBadge({
  tone = "neutral",
  children,
}: {
  tone?: Tone;
  children: ReactNode;
}) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

export function StatTile({
  label,
  value,
  detail,
  tone,
}: {
  label: string;
  value: ReactNode;
  detail?: ReactNode;
  tone?: Tone;
}) {
  return (
    <div className={`stat-tile${tone ? ` stat-${tone}` : ""}`}>
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
      {detail ? <span className="stat-detail">{detail}</span> : null}
    </div>
  );
}

export function PageHeader({
  title,
  subtitle,
  actions,
}: {
  title: string;
  subtitle?: string;
  actions?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div>
        <h1>{title}</h1>
        {subtitle ? <p className="page-subtitle">{subtitle}</p> : null}
      </div>
      {actions ? <div className="page-actions">{actions}</div> : null}
    </header>
  );
}

/**
 * A calm grouping primitive. The summary is a single line; the body is open
 * by default so existing critical cards stay visible, but a user can fold a
 * group away. Safety-critical content must never live inside a closed group.
 */
export function Section({
  title,
  summary,
  count,
  defaultOpen = true,
  children,
  bodyClassName,
  testId,
}: {
  title: string;
  summary?: string;
  count?: ReactNode;
  defaultOpen?: boolean;
  children: ReactNode;
  bodyClassName?: string;
  testId?: string;
}) {
  const { expert } = useUiMode();
  return (
    <details
      className="ui-section"
      open={expert || defaultOpen}
      data-testid={testId}
    >
      <summary className="ui-section-summary">
        <span className="ui-section-heading">
          <strong>{title}</strong>
          {summary ? <span className="ui-section-subtitle">{summary}</span> : null}
        </span>
        {count !== undefined ? (
          <span className="ui-section-count">{count}</span>
        ) : null}
      </summary>
      <div className={`ui-section-body${bodyClassName ? ` ${bodyClassName}` : ""}`}>
        {children}
      </div>
    </details>
  );
}

/** A quiet technical reveal. Never use it to hide an approval/refusal state. */
export function Disclosure({
  label,
  children,
  testId,
}: {
  label: string;
  children: ReactNode;
  testId?: string;
}) {
  return (
    <details className="ui-disclosure" data-testid={testId}>
      <summary>{label}</summary>
      <div className="ui-disclosure-body">{children}</div>
    </details>
  );
}

/**
 * A quiet identifier, hash, selector or endpoint. It is deliberately a span,
 * not a button: several cards are contractually read-only and the browser
 * tests assert that they contain no controls. The title carries the label.
 */
export function Token({
  children,
  label,
  className,
  testId,
}: {
  children: ReactNode;
  label?: string;
  className?: string;
  testId?: string;
}) {
  return (
    <span
      className={`ui-token${className ? ` ${className}` : ""}`}
      title={label}
      data-testid={testId}
    >
      <span className="ui-token-value">{children}</span>
    </span>
  );
}

export function QuietStat({
  label,
  value,
  detail,
}: {
  label: string;
  value: ReactNode;
  detail?: ReactNode;
}) {
  return (
    <div className="quiet-stat">
      <span className="quiet-stat-label">{label}</span>
      <span className="quiet-stat-value">{value}</span>
      {detail ? <span className="quiet-stat-detail">{detail}</span> : null}
    </div>
  );
}

export function StatusDot({
  tone = "neutral",
  children,
}: {
  tone?: Tone;
  children: ReactNode;
}) {
  return (
    <span className={`ui-status ui-status-${tone}`}>
      <span className="ui-status-dot" aria-hidden="true" />
      <span>{children}</span>
    </span>
  );
}

export function QueueRow({
  title,
  meta,
  status,
  action,
  testId,
}: {
  title: ReactNode;
  meta?: ReactNode;
  status?: ReactNode;
  action?: ReactNode;
  testId?: string;
}) {
  return (
    <div className="queue-row" data-testid={testId}>
      <div className="queue-row-main">
        <strong>{title}</strong>
        {meta ? <span className="queue-row-meta">{meta}</span> : null}
      </div>
      {status ? <div className="queue-row-status">{status}</div> : null}
      {action ? <div className="queue-row-action">{action}</div> : null}
    </div>
  );
}

export interface Column<T> {
  key: string;
  header: string;
  render?: (row: T) => ReactNode;
  className?: string;
}

export function DataTable<T>({
  columns,
  rows,
  rowKey,
  empty = "No rows returned.",
  caption,
  rowDetail,
  rowId,
}: {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T, index: number) => string;
  empty?: string;
  caption?: string;
  rowDetail?: (row: T) => ReactNode;
  rowId?: (row: T) => string | undefined;
}) {
  if (rows.length === 0) return <EmptyState title={empty} />;
  return (
    <div className="table-wrap">
      <table>
        {caption ? <caption>{caption}</caption> : null}
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.key} scope="col" className={column.className}>
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => {
            const key = rowKey(row, index);
            const detail = rowDetail?.(row);
            return (
              <Fragment key={key}>
                <tr id={rowId?.(row)}>
                  {columns.map((column) => (
                    <td key={column.key} className={column.className}>
                      {column.render
                        ? column.render(row)
                        : String((row as Record<string, unknown>)[column.key] ?? "—")}
                    </td>
                  ))}
                </tr>
                {detail ? (
                  <tr className="table-detail-row">
                    <td colSpan={columns.length}>{detail}</td>
                  </tr>
                ) : null}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function JsonBlock({ value, label }: { value: unknown; label: string }) {
  return (
    <details className="json-block">
      <summary>{label}</summary>
      <pre>{JSON.stringify(value, null, 2)}</pre>
    </details>
  );
}
