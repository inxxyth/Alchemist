import {
  formatDate,
  formatDateTime,
  formatMetricValue,
  plainActionClass,
  plainAggregation,
  plainAutonomy,
  plainConfidence,
  plainDataset,
  plainDestination,
  plainDqTitle,
  plainGrade,
  plainMetricDefinition,
  plainMetricTitle,
  plainRefusal,
  plainRole,
  plainScopeLine,
  plainSeverity,
  plainStatus,
  plainSubgroup,
  plainText,
  plainUnit,
} from "../plain";
import type {
  ActionProposal,
  Decomposition,
  EvidenceItem,
  InvestigationArtifact,
  RefusalPayload,
  TrendPoint,
} from "../types";

function formatValue(value: number | string | boolean | null): string {
  if (value === null) return "—";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(2);
  return String(value);
}

function plainBarLabel(label: string): string {
  if (/^\d+[A-Za-z]$/.test(label)) return `Section ${label}`;
  if (/^Section\b/i.test(label)) return label.replace(/^section\b/i, "Section");
  if (/^Subgroup:\s*/i.test(label)) {
    const group = label.replace(/^Subgroup:\s*/i, "");
    return `Students with a ${plainSubgroup(group)}`;
  }
  return label.replaceAll("_", " ");
}

function KpiTiles({ decomposition }: { decomposition: Decomposition }) {
  const tiles = decomposition.data.tiles ?? [];
  return (
    <section
      className="enterprise-section"
      data-section="kpi_tiles"
      data-decomposition={decomposition.id}
    >
      <h3>{plainText(decomposition.title)}</h3>
      <div className="enterprise-kpi-row">
        {tiles.map((tile) => (
          <article
            key={tile.label}
            className="enterprise-kpi"
            data-evidence-id={tile.evidence_id ?? undefined}
          >
            <span className="enterprise-kpi-label">{plainText(tile.label)}</span>
            <strong className="enterprise-kpi-value">
              {formatValue(tile.value)}
              {tile.unit ? ` ${plainUnit(tile.unit)}` : ""}
            </strong>
          </article>
        ))}
      </div>
    </section>
  );
}

function DriverBars({ decomposition }: { decomposition: Decomposition }) {
  const bars = decomposition.data.bars ?? [];
  const maxAbs = Math.max(
    1,
    ...bars.map((bar) => (typeof bar.value === "number" && !bar.suppressed ? Math.abs(bar.value) : 0)),
  );

  return (
    <section
      className="enterprise-section"
      data-section="driver_bars"
      data-decomposition={decomposition.id}
    >
      <h3>{plainText(decomposition.title)}</h3>
      <ul className="enterprise-bars">
        {bars.map((bar) => {
          const width =
            typeof bar.value === "number" && !bar.suppressed
              ? Math.max(2, Math.min(100, (Math.abs(bar.value) / maxAbs) * 100))
              : 0;
          const positive = typeof bar.value === "number" && bar.value > 0;
          return (
            <li
              key={bar.label}
              className={bar.suppressed ? "enterprise-bar is-suppressed" : "enterprise-bar"}
              data-suppressed={bar.suppressed ? "true" : "false"}
              data-evidence-id={bar.evidence_id ?? undefined}
            >
              <span className="enterprise-bar-label">{plainBarLabel(bar.label)}</span>
              {bar.suppressed ? (
                <span className="enterprise-suppressed">Suppressed — small cell value hidden</span>
              ) : (
                <>
                  <span className="enterprise-bar-track" aria-hidden="true">
                    <span
                      className={positive ? "enterprise-bar-fill is-positive" : "enterprise-bar-fill"}
                      style={{ width: `${width}%` }}
                    />
                  </span>
                  <span className="enterprise-bar-value">
                    {formatValue(bar.value)}
                    {bar.unit ? ` ${plainUnit(bar.unit)}` : ""}
                  </span>
                </>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function trendGeometry(points: TrendPoint[]) {
  const vals: number[] = [];
  for (const point of points) {
    if (typeof point.value === "number" && !point.suppressed) vals.push(point.value);
    if (typeof point.control_value === "number" && !point.suppressed) vals.push(point.control_value);
  }
  if (vals.length === 0) return null;
  let min = Math.min(...vals);
  let max = Math.max(...vals);
  if (min === max) {
    min -= 1;
    max += 1;
  }
  const pad = (max - min) * 0.12;
  min -= pad;
  max += pad;
  const W = 620;
  const H = 210;
  const left = 46;
  const right = 18;
  const top = 20;
  const bottom = 34;
  const plotW = W - left - right;
  const plotH = H - top - bottom;
  const xFor = (index: number) =>
    points.length <= 1 ? left + plotW / 2 : left + (index / (points.length - 1)) * plotW;
  const yFor = (value: number) => top + ((max - value) / (max - min)) * plotH;
  const primary = points
    .map((point, index) =>
      typeof point.value === "number" && !point.suppressed
        ? `${xFor(index).toFixed(1)},${yFor(point.value).toFixed(1)}`
        : null,
    )
    .filter((v): v is string => Boolean(v))
    .join(" ");
  const control = points
    .map((point, index) =>
      typeof point.control_value === "number" && !point.suppressed
        ? `${xFor(index).toFixed(1)},${yFor(point.control_value).toFixed(1)}`
        : null,
    )
    .filter((v): v is string => Boolean(v))
    .join(" ");
  const gridValues = [
    min + (max - min) * 0.25,
    min + (max - min) * 0.5,
    min + (max - min) * 0.75,
    min + (max - min) * 0.9,
  ];
  return { W, H, left, right, top, bottom, plotW, plotH, xFor, yFor, primary, control, gridValues };
}

function TrendVsControl({ decomposition }: { decomposition: Decomposition }) {
  const points = decomposition.data.points ?? [];
  const valueLabel = decomposition.data.value_label ?? "Target";
  const controlLabel = decomposition.data.control_label ?? "Control";
  const chart = trendGeometry(points);

  return (
    <section
      className="enterprise-section"
      data-section="trend_vs_control"
      data-decomposition={decomposition.id}
    >
      <h3>{plainText(decomposition.title)}</h3>
      {chart ? (
        <div className="ent-trend-chart">
          <div className="ent-trend-legend">
            <span>
              <span className="ent-dot is-primary" aria-hidden="true" /> {valueLabel}
            </span>
            <span>
              <span className="ent-dot is-control" aria-hidden="true" /> {controlLabel}
            </span>
          </div>
          <svg
            viewBox={`0 0 ${chart.W} ${chart.H}`}
            role="img"
            aria-label={`${decomposition.title}: ${valueLabel} versus ${controlLabel}`}
          >
            {chart.gridValues.map((value) => {
              const y = chart.yFor(value);
              return (
                <g key={value}>
                  <line
                    x1={chart.left}
                    x2={chart.W - chart.right}
                    y1={y}
                    y2={y}
                    stroke="#e3ddd0"
                    strokeWidth="1"
                    strokeDasharray="3 4"
                  />
                  <text x={chart.left - 8} y={y + 3} textAnchor="end" fontSize="9" fill="#687670">
                    {value.toFixed(1)}
                  </text>
                </g>
              );
            })}
            {points.map((point, index) => (
              <text
                key={`x-${point.label}`}
                x={chart.xFor(index)}
                y={chart.H - 10}
                textAnchor="middle"
                fontSize="9"
                fill="#687670"
              >
                {point.label.replace(/^Week\s+/i, "W")}
              </text>
            ))}
            {chart.primary ? (
              <polyline
                points={chart.primary}
                fill="none"
                stroke="#e05a3a"
                strokeWidth="2.4"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            ) : null}
            {chart.control ? (
              <polyline
                points={chart.control}
                fill="none"
                stroke="#155e50"
                strokeWidth="2"
                strokeDasharray="5 4"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            ) : null}
            {points.map((point, index) =>
              typeof point.value === "number" && !point.suppressed ? (
                <circle
                  key={`p-${point.label}`}
                  cx={chart.xFor(index)}
                  cy={chart.yFor(point.value)}
                  r="3.2"
                  fill="#fffdf8"
                  stroke="#e05a3a"
                  strokeWidth="1.8"
                />
              ) : null,
            )}
            {points.map((point, index) =>
              typeof point.control_value === "number" && !point.suppressed ? (
                <circle
                  key={`c-${point.label}`}
                  cx={chart.xFor(index)}
                  cy={chart.yFor(point.control_value)}
                  r="3"
                  fill="#fffdf8"
                  stroke="#155e50"
                  strokeWidth="1.6"
                />
              ) : null,
            )}
          </svg>
        </div>
      ) : null}
      <div className="enterprise-table-scroll enterprise-trend-table">
        <table className="enterprise-table">
          <thead>
            <tr>
              <th>Period</th>
              <th>{valueLabel}</th>
              <th>{controlLabel}</th>
            </tr>
          </thead>
          <tbody>
            {points.map((point) => (
              <tr key={point.label} data-suppressed={point.suppressed ? "true" : "false"}>
                <td>{point.label}</td>
                <td data-evidence-id={point.evidence_id ?? undefined}>
                  {formatValue(point.value)}
                </td>
                <td data-evidence-id={point.control_evidence_id ?? undefined}>
                  {formatValue(point.control_value)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function DecompositionSection({ decomposition }: { decomposition: Decomposition }) {
  if (decomposition.kind === "kpi_tiles") return <KpiTiles decomposition={decomposition} />;
  if (decomposition.kind === "driver_bars") return <DriverBars decomposition={decomposition} />;
  if (decomposition.kind === "trend_vs_control") {
    return <TrendVsControl decomposition={decomposition} />;
  }
  return null;
}

function HypothesesTable({ artifact }: { artifact: InvestigationArtifact }) {
  return (
    <section className="enterprise-section" data-section="hypotheses">
      <h3>Ranked hypotheses</h3>
      <ol className="enterprise-hypotheses">
        {artifact.hypotheses.map((hypothesis) => (
          <li
            className="enterprise-hyp"
            key={hypothesis.rank}
            data-evidence-grade={hypothesis.evidence_grade}
            data-evidence-ids={hypothesis.evidence_ids.join(" ")}
          >
            <span className="enterprise-hyp-rank" aria-label={`Rank ${hypothesis.rank}`}>
              {hypothesis.rank}
            </span>
            <div>
              <h4>{plainText(hypothesis.statement)}</h4>
              <p>{plainText(hypothesis.rationale)}</p>
            </div>
            <div className="enterprise-hyp-tags">
              <span className={`ent-grade grade-${hypothesis.evidence_grade.toLowerCase()}`}>
                {plainGrade(hypothesis.evidence_grade)}
              </span>
              <span className="ent-confidence">{plainConfidence(hypothesis.confidence)}</span>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

function EvidenceTable({ items }: { items: EvidenceItem[] }) {
  return (
    <details className="enterprise-section ent-audit-details" data-section="evidence_ledger">
      <summary>
        <span>Supporting records for audit</span>
        <span className="ent-meta-chip">
          {items.length} {items.length === 1 ? "record" : "records"}
        </span>
      </summary>
      <div className="enterprise-table-scroll">
        <table className="enterprise-table">
          <thead>
            <tr>
              <th>Record</th>
              <th>Measure</th>
              <th>Value</th>
              <th>As of</th>
              <th>Calculation</th>
              <th>Aggregate hash</th>
              <th>Notes</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.evidence_id} data-evidence-row={item.evidence_id}>
                <td>
                  <code>{item.evidence_id}</code>
                </td>
                <td>{plainMetricTitle(item.metric_id, item.metric_id)}</td>
                <td>{formatMetricValue(item.value, item.unit)}</td>
                <td>{formatDate(item.as_of)}</td>
                <td>{item.calculation}</td>
                <td>
                  <code>{item.row_range_or_aggregate_hash}</code>
                </td>
                <td>{item.caveats.length > 0 ? item.caveats.map(plainText).join("; ") : "None"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

function ActionCards({ actions }: { actions: ActionProposal[] }) {
  return (
    <section className="enterprise-section" data-section="actions">
      <div className="ent-section-head">
        <h3>What you can do next</h3>
        <span className="ent-meta-chip">Nothing happens without a person approving it</span>
      </div>
      <div className="enterprise-actions">
        {actions.map((action) => (
          <article
            key={action.action_id}
            className="enterprise-action-card"
            data-action-type={action.action_type}
            data-action-id={action.action_id}
            data-evidence-ids={action.evidence_ids.join(" ")}
          >
            <h4>
              {plainText(action.title)} <span className="enterprise-tag">Proposed</span>
            </h4>
            <p>{plainText(action.rationale)}</p>
            <dl>
              <dt>Owner</dt>
              <dd>{plainRole(action.owner_role)}</dd>
              <dt>Kind of action</dt>
              <dd>{plainActionClass(action.action_class)}</dd>
              <dt>How far Alan can act alone</dt>
              <dd>{plainAutonomy(action.autonomy_level)}</dd>
              <dt>Where it goes</dt>
              <dd>{plainDestination(action.destination)}</dd>
              <dt>Time needed</dt>
              <dd>{action.effort}</dd>
              <dt>What happens</dt>
              <dd>{plainText(action.expected_effect)}</dd>
            </dl>
            <p className="enterprise-gate-note" data-gate-rule="Stages through the Gate only">
              A named member of staff with authority must approve before anything happens. Nothing
              is sent or written from this card.
            </p>
          </article>
        ))}
      </div>
    </section>
  );
}

export function RefusalNotice({ refusal }: { refusal: RefusalPayload }) {
  const plain = plainRefusal(refusal);
  return (
    <section className="enterprise-refusal" data-refusal-code={refusal.code} role="status">
      <div className="ent-refusal-eyebrow">
        <svg width="14" height="14" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M10 2.8 16 5v4.4c0 3.6-2.4 6.5-6 7.8-3.6-1.3-6-4.2-6-7.8V5z" />
          <path d="M10 7v3.2M10 12.8v.2" />
        </svg>
        A clear answer · missing or out-of-date records
      </div>
      <h3>{plain.message}</h3>
      <div className="ent-refusal-grid">
        {plain.missing && plain.missing.length > 0 ? (
          <div className="ent-refusal-col">
            <h4>What is missing</h4>
            <ul>
              {plain.missing.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {plain.next_steps && plain.next_steps.length > 0 ? (
          <div className="ent-refusal-col">
            <h4>What you can try next</h4>
            <ul>
              {plain.next_steps.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>
    </section>
  );
}

export function InvestigationCanvas({
  artifact,
  refusal,
}: {
  artifact?: InvestigationArtifact;
  refusal?: RefusalPayload;
}) {
  if (refusal) {
    return <RefusalNotice refusal={refusal} />;
  }
  if (!artifact) {
    return (
      <section className="enterprise-empty">
        <p>No investigation artifact is loaded for this thread yet.</p>
      </section>
    );
  }

  const dqTexts = new Set(artifact.data_quality.map((finding) => plainText(finding.message)));
  const extraCaveats = artifact.caveats.map(plainText).filter((caveat) => !dqTexts.has(caveat));
  const followMetricId = String(artifact.follow_up.metric_id ?? "");
  const followMetric =
    artifact.metric_definitions.find((definition) => definition.metric_id === followMetricId)?.title ??
    plainMetricTitle(followMetricId, "this measure");
  const recheckDays = artifact.follow_up.recheck_after_days;
  const followStatus = artifact.follow_up.status;

  return (
    <article className="enterprise-canvas" data-topic={artifact.topic}>
      <header className="enterprise-canvas-header">
        <div className="ent-eyebrow" style={{ color: "#ffb49f" }}>
          Investigation
        </div>
        <h2>{plainText(artifact.title)}</h2>
        <p>{plainText(artifact.findings[0]?.text)}</p>
        <div className="enterprise-meta">
          <span>As of {formatDateTime(artifact.as_of)}</span>
          <span>{plainStatus(artifact.status)}</span>
          <span>{plainScopeLine(artifact.scope)}</span>
        </div>
        <details className="ent-scope-details">
          <summary>What this covers and assumes</summary>
          <ul>
            {artifact.assumptions.map((assumption) => (
              <li key={assumption}>{plainText(assumption)}</li>
            ))}
          </ul>
        </details>
      </header>

      <section className="enterprise-section" data-section="findings">
        <h3>Answer and findings</h3>
        <ul className="enterprise-findings">
          {artifact.findings.map((finding, index) => (
            <li
              key={finding.id}
              data-finding-id={finding.id}
              data-evidence-ids={finding.evidence_ids.join(" ")}
            >
              <span className="enterprise-finding-mark">{index + 1}</span>
              <span>{plainText(finding.text)}</span>
            </li>
          ))}
        </ul>
      </section>

      {artifact.decompositions.map((decomposition) => (
        <DecompositionSection key={decomposition.id} decomposition={decomposition} />
      ))}

      <HypothesesTable artifact={artifact} />

      <section className="enterprise-section" data-section="caveats">
        <h3>Caveats and limitations</h3>
        <ul className="enterprise-plain-list">
          {extraCaveats.length > 0 ? (
            extraCaveats.map((caveat) => <li key={caveat}>{caveat}</li>)
          ) : (
            <li>No other limitations noted.</li>
          )}
        </ul>
      </section>

      <section className="enterprise-section" data-section="data_quality">
        <div className="ent-section-head">
          <h3>Record checks</h3>
          <span className="ent-meta-chip">
            {artifact.data_quality.length}{" "}
            {artifact.data_quality.length === 1 ? "thing to check" : "things to check"}
          </span>
        </div>
        <ul className="ent-dq-grid">
          {artifact.data_quality.map((finding) => (
            <li
              key={`${finding.code}-${finding.dataset}-${finding.message}`}
              className={`enterprise-dq sev-${finding.severity}`}
              data-dq-code={finding.code}
            >
              <div className="enterprise-dq-head">
                <span className="enterprise-dq-code">{plainDqTitle(finding.code)}</span>
                <span className="ent-sev-pill">{plainSeverity(finding.severity)}</span>
              </div>
              <p>
                {plainDataset(finding.dataset)} — {plainText(finding.message)}
              </p>
              <p className="ent-remediation">{plainText(finding.remediation)}</p>
            </li>
          ))}
        </ul>
      </section>

      <EvidenceTable items={artifact.evidence_ledger} />
      <ActionCards actions={artifact.actions} />

      <section className="enterprise-section" data-section="metric_definitions">
        <h3>How the numbers are measured</h3>
        <ul className="enterprise-plain-list is-neutral">
          {artifact.metric_definitions.map((definition) => (
            <li
              key={definition.metric_id}
              data-metric-id={definition.metric_id}
              data-metric-version={definition.version}
            >
              <strong>{plainMetricTitle(definition.metric_id, definition.title)}</strong> —{" "}
              {plainMetricDefinition(definition.metric_id, definition.definition)}{" "}
              Measured as a {plainAggregation(definition.aggregation)}
              {definition.unit ? `, shown in ${plainUnit(definition.unit)}` : ""}.
            </li>
          ))}
        </ul>
      </section>

      <section className="enterprise-section" data-section="follow_up">
        <h3>Follow-up</h3>
        <div className="enterprise-followup">
          <span>
            We will check <strong>{plainText(followMetric)}</strong> again
            {recheckDays !== undefined && recheckDays !== null ? ` after ${String(recheckDays)} days` : ""}.
            Status: {plainStatus(typeof followStatus === "string" ? followStatus : undefined)}.
          </span>
        </div>
      </section>
    </article>
  );
}
