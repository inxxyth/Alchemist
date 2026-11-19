// Typed answer blocks: the answer's numbers, table, clause and graph path as
// data, never as prose. The server decides the block kind and supplies every
// value; this component only chooses the layout. A block never renders a value
// the payload did not carry — a missing path count shows nothing at all rather
// than a zero. Generic captions are localized; clause text and schema hops are
// source facts and are never translated.

import type { AnswerBlock, ChatMessage } from "../../lib/chat";
import { blocksOf, formatAsOf, shortHash } from "../../lib/chat";
import {
  clauseArabicLabel,
  clauseCaption,
  clauseEnglishLabel,
} from "../../lib/clause";
import { useLocale } from "../LocaleProvider";

/** The graph walk, in order. A different shape renders as it arrived. */
const GRAPH_HOPS = ["Student", "RiskFlag", "Standard", "Policy"];

function hopsOf(block: AnswerBlock): string[] {
  if (typeof block.path !== "string") return [];
  const parsed = block.path.split("→").map((hop) => hop.trim()).filter(Boolean);
  return parsed.length > 0 ? parsed : GRAPH_HOPS.slice(0, 1);
}

function Meta({ block }: { block: AnswerBlock }) {
  const { t } = useLocale();
  const parts: string[] = [];
  if (block.source) parts.push(block.source);
  if (block.as_of) parts.push(t("asOf", { as_of: formatAsOf(block.as_of) }));
  if (parts.length === 0) return null;
  return <span className="alan-block-meta">{parts.join(" · ")}</span>;
}

function MetricBlock({ block }: { block: AnswerBlock }) {
  return (
    <div className="alan-block alan-block-metric" data-testid="alan-block-metric">
      <span className="alan-block-metric-label">{block.label}</span>
      <span className="alan-block-metric-value">
        {block.value}
        {block.unit ? <span className="alan-block-unit">{block.unit}</span> : null}
      </span>
      <Meta block={block} />
    </div>
  );
}

function TableBlock({ block }: { block: AnswerBlock }) {
  const { t } = useLocale();
  const columns = block.columns ?? [];
  const rows = block.rows ?? [];
  return (
    <div className="alan-block alan-block-table" data-testid="alan-block-table">
      <div className="alan-block-table-wrap">
        <table>
          <caption>{block.title ?? t("tableCaption")}</caption>
          <thead>
            <tr>
              {columns.map((column, index) => (
                <th key={`${column}-${index}`} scope="col">
                  {column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, rowIndex) => (
              <tr key={rowIndex}>
                {row.map((cell, cellIndex) =>
                  cellIndex === 0 ? (
                    // The first column names the row, so it is a header too.
                    <th key={`${rowIndex}-${cellIndex}`} scope="row">
                      {cell}
                    </th>
                  ) : (
                    <td key={`${rowIndex}-${cellIndex}`}>{cell}</td>
                  ),
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Meta block={block} />
    </div>
  );
}

function ClauseBlock({ block }: { block: AnswerBlock }) {
  const { locale, t } = useLocale();
  const label = block.clause_number ?? block.clause_id ?? "—";
  const caption = clauseCaption(block);
  return (
    <div className="alan-block alan-block-clause" data-testid="alan-block-clause">
      <span className="alan-block-clause-heading">
        {t("clauseLabel", { clause: label })}
      </span>
      <span className="alan-block-clause-title">
        {caption.english || clauseEnglishLabel(locale)}
      </span>
      {caption.arabic ? (
        <span
          className="alan-block-clause-ar"
          dir="rtl"
          lang="ar"
          data-testid="alan-clause-arabic"
        >
          {caption.arabic}
        </span>
      ) : (
        <span
          className="alan-block-clause-missing"
          data-testid="alan-clause-arabic-missing"
        >
          {clauseArabicLabel(locale)}
        </span>
      )}
      <span className="alan-block-meta">
        {[block.clause_id, block.policy_pack_version
          ? t("packPrefixShort", { pack: shortHash(block.policy_pack_version) })
          : ""].filter(Boolean).join(" · ")}
      </span>
    </div>
  );
}

function GraphBlock({ block }: { block: AnswerBlock }) {
  const { t } = useLocale();
  const hops = hopsOf(block);
  return (
    <div className="alan-block alan-block-graph" data-testid="alan-block-graph">
      <ol className="alan-block-path" aria-label={t("evidencePath")}>
        {hops.map((hop, index) => (
          <li key={`${hop}-${index}`} className="alan-block-hop">
            {hop}
          </li>
        ))}
      </ol>
      {typeof block.path_count === "number" ? (
        <span className="alan-block-meta">
          {t("pathCount", { count: block.path_count })}
          {block.risk_type ? ` · ${block.risk_type}` : ""}
        </span>
      ) : null}
    </div>
  );
}

function Block({ block }: { block: AnswerBlock }) {
  switch (block.kind) {
    case "metric":
      return <MetricBlock block={block} />;
    case "table":
      return <TableBlock block={block} />;
    case "clause":
      return <ClauseBlock block={block} />;
    case "graph":
      return <GraphBlock block={block} />;
    default:
      return null;
  }
}

/**
 * Renders nothing at all when a message has no blocks: a refusal and a plain
 * answer must not gain an empty card.
 */
export function AnswerBlocks({ message }: { message: ChatMessage }) {
  const blocks = blocksOf(message);
  if (blocks.length === 0) return null;
  return (
    <div className="alan-blocks">
      {blocks.map((block, index) => (
        <Block key={`${block.kind}-${index}`} block={block} />
      ))}
    </div>
  );
}
