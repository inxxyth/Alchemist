import { useMemo } from "react";
import type { GraphEdge, GraphNode } from "../api/types";
import { formatPercent, humanize, truncate } from "../lib/format";
import { EmptyState } from "./Ui";

const COLUMNS: Record<string, number> = {
  Subject: 80,
  Student: 80,
  RiskFlag: 430,
  Standard: 740,
};
const COLORS: Record<string, string> = {
  Subject: "var(--series-1)",
  Student: "var(--series-1)",
  RiskFlag: "var(--series-2)",
  Standard: "var(--series-3)",
};

function nodeLabel(node: GraphNode): string {
  if (node.type === "Student" || node.type === "Subject") {
    return truncate(node.label, 24);
  }
  if (node.type === "RiskFlag") return truncate(humanize(node.label || node.detail), 26);
  return truncate(node.label || "Policy standard", 26);
}

function columnOf(type: string): number {
  return type in COLUMNS ? COLUMNS[type] : COLUMNS.Standard;
}

export function GraphView({
  nodes,
  edges,
  score,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  score?: number;
}) {
  const layout = useMemo(() => {
    const byColumn = new Map<number, GraphNode[]>();
    for (const node of nodes) {
      const x = columnOf(node.type);
      const list = byColumn.get(x) ?? [];
      list.push(node);
      byColumn.set(x, list);
    }
    const positions = new Map<string, { x: number; y: number }>();
    let tallest = 1;
    for (const [x, list] of byColumn) {
      tallest = Math.max(tallest, list.length);
      list.forEach((node, index) => {
        positions.set(node.id, { x, y: 52 + index * 58 });
      });
    }
    return {
      positions,
      width: 980,
      height: Math.max(320, tallest * 58 + 72),
    };
  }, [nodes]);

  if (nodes.length === 0) {
    return (
      <EmptyState
        title="No graph nodes for this school yet."
        detail="Run the SIS bridge to populate Student and RiskFlag nodes."
      />
    );
  }

  return (
    <div className="graph-view">
      <div className="graph-legend" aria-label="Legend">
        {(["Subject", "Student", "RiskFlag", "Standard"] as const)
          .filter((type) => nodes.some((node) => node.type === type))
          .map((type) => (
            <span key={type} className="legend-item">
              <i aria-hidden="true" style={{ background: COLORS[type] }} />
              {type}
            </span>
          ))}
        {score !== undefined ? (
          <span className="legend-score">Alignment {formatPercent(score)}</span>
        ) : null}
      </div>
      <svg
        className="graph-svg"
        viewBox={`0 0 ${layout.width} ${layout.height}`}
        role="img"
        aria-label={`Knowledge graph with ${nodes.length} nodes and ${edges.length} edges`}
      >
        <defs>
          <marker
            id="graph-arrow"
            viewBox="0 0 10 10"
            refX="9"
            refY="5"
            markerWidth="6"
            markerHeight="6"
            orient="auto-start-reverse"
          >
            <path d="M 0 0 L 10 5 L 0 10 z" fill="var(--muted)" />
          </marker>
        </defs>
        {edges.map((edge, index) => {
          const from = layout.positions.get(edge.source);
          const to = layout.positions.get(edge.target);
          if (!from || !to) return null;
          return (
            <line
              key={`${edge.source}-${edge.target}-${index}`}
              x1={from.x + 7}
              y1={from.y}
              x2={to.x - 9}
              y2={to.y}
              stroke="var(--gridline)"
              strokeWidth="1.5"
              markerEnd="url(#graph-arrow)"
            >
              <title>{edge.type}</title>
            </line>
          );
        })}
        {nodes.map((node) => {
          const point = layout.positions.get(node.id);
          if (!point) return null;
          return (
            <g
              key={node.id}
              className="graph-node"
              transform={`translate(${point.x},${point.y})`}
              tabIndex={0}
              aria-label={`${node.type}: ${nodeLabel(node)}`}
            >
              <circle r="7" fill={COLORS[node.type] ?? COLORS.Standard} />
              <text x="13" y="4">
                {nodeLabel(node)}
              </text>
              <title>{`${node.type} · ${node.label}`}</title>
            </g>
          );
        })}
      </svg>
      <details className="json-block graph-table">
        <summary>Table view ({nodes.length} nodes, {edges.length} edges)</summary>
        <table>
          <thead>
            <tr>
              <th scope="col">Node</th>
              <th scope="col">Type</th>
              <th scope="col">Connections</th>
            </tr>
          </thead>
          <tbody>
            {nodes.map((node) => (
              <tr key={node.id}>
                <td>{node.label}</td>
                <td>{node.type}</td>
                <td>
                  {edges.filter((edge) => edge.source === node.id || edge.target === node.id).length}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}
