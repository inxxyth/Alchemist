import { useMemo, useState } from "react";
import { api } from "../api/client";
import type { CurriculumCitation, CurriculumResponse } from "../api/types";
import {
  DataTable,
  ErrorState,
  JsonBlock,
  Loading,
  PageHeader,
  StatTile,
  StatusBadge,
} from "../components/Ui";
import { GraphView } from "../components/GraphView";
import { formatPercent, humanize } from "../lib/format";
import { parseLessonPlan, type LessonBlock } from "../lib/lessonPlan";

function LessonBlocks({ blocks }: { blocks: LessonBlock[] }) {
  const groups: { kind: LessonBlock["kind"]; level?: number; items: string[] }[] = [];
  for (const block of blocks) {
    if (block.kind === "bullet" || block.kind === "ordered") {
      const last = groups[groups.length - 1];
      if (last?.kind === block.kind) last.items.push(block.text);
      else groups.push({ kind: block.kind, items: [block.text] });
    } else {
      groups.push({ kind: block.kind, level: block.level, items: [block.text] });
    }
  }
  return (
    <div className="lesson-blocks">
      {groups.map((group, index) => {
        if (group.kind === "heading") {
          const heading = group.items[0];
          return group.level && group.level <= 2 ? (
            <h3 key={index}>{heading}</h3>
          ) : (
            <h4 key={index}>{heading}</h4>
          );
        }
        if (group.kind === "bullet") {
          return (
            <ul key={index}>
              {group.items.map((item, itemIndex) => (
                <li key={itemIndex}>{item}</li>
              ))}
            </ul>
          );
        }
        if (group.kind === "ordered") {
          return (
            <ol key={index}>
              {group.items.map((item, itemIndex) => (
                <li key={itemIndex}>{item}</li>
              ))}
            </ol>
          );
        }
        return <p key={index}>{group.items[0]}</p>;
      })}
    </div>
  );
}

export function Curriculum() {
  const [lessonPlan, setLessonPlan] = useState("");
  const [subject, setSubject] = useState("Mathematics");
  const [grade, setGrade] = useState(7);
  const [result, setResult] = useState<CurriculumResponse | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setLoading(true);
    setError(null);
    try {
      setResult(
        await api.harmonize({
          lesson_plan: lessonPlan,
          subject,
          grade_level: grade,
        }),
      );
    } catch (problem) {
      setError(problem);
    } finally {
      setLoading(false);
    }
  }

  const parsedPlan = useMemo(
    () => parseLessonPlan(result?.enhanced_lesson_plan ?? ""),
    [result?.enhanced_lesson_plan],
  );
  const aligned = result?.aligned_competencies ?? [];
  const gaps = result?.gaps ?? [];
  const totalStrands = aligned.length + gaps.length;
  const citationByCode = useMemo(() => {
    const map = new Map<string, CurriculumCitation>();
    for (const citation of result?.citations ?? []) {
      if (citation.standard_code) map.set(citation.standard_code, citation);
    }
    return map;
  }, [result?.citations]);
  const graphNodes = result
    ? [
        { id: "subject", label: result.subject, type: "Subject" },
        ...aligned.map((item) => ({
          id: item.node_id,
          label: `${item.code} · ${item.name}`,
          type: "Standard",
          detail: item.description,
        })),
      ]
    : [];
  const graphEdges = aligned.map((item) => ({
    source: "subject",
    target: item.node_id,
    type: "ALIGNED_WITH",
  }));
  const uniqueCitations = new Set(
    result?.citations.map((citation) => citation.standard_code ?? citation.heading) ?? [],
  ).size;

  return (
    <div className="page">
      <PageHeader
        title="Curriculum harmoniser"
        subtitle="Align a lesson plan to the school's framework, with cited competencies and explicit gaps."
      />
      <form className="card form-stack" onSubmit={submit}>
        <label>
          Lesson plan
          <textarea
            minLength={20}
            required
            rows={8}
            value={lessonPlan}
            onChange={(event) => setLessonPlan(event.target.value)}
            placeholder="Paste the lesson plan, objectives, activities and assessment…"
          />
        </label>
        <div className="form-row">
          <label>
            Subject
            <input
              required
              value={subject}
              onChange={(event) => setSubject(event.target.value)}
            />
          </label>
          <label>
            Grade
            <input
              type="number"
              min="1"
              max="12"
              value={grade}
              onChange={(event) => setGrade(Number(event.target.value))}
            />
          </label>
          <button type="submit" className="btn btn-primary" disabled={loading}>
            {loading ? "Analysing…" : "Harmonise"}
          </button>
        </div>
      </form>
      {error ? <ErrorState error={error} /> : null}
      {loading ? <Loading label="Matching lesson evidence to competencies…" /> : null}
      {result ? (
        <>
          <section className="stat-grid">
            <StatTile
              label="Alignment"
              value={formatPercent(result.alignment_score)}
              detail={`${aligned.length} of ${totalStrands} strands evidenced`}
              tone={
                result.alignment_score >= 80
                  ? "good"
                  : result.alignment_score >= 50
                    ? "warning"
                    : "serious"
              }
            />
            <StatTile
              label="Evidence coverage"
              value={`${aligned.length}/${totalStrands || 0}`}
              detail={`${gaps.length} gap(s) remain`}
              tone={gaps.length ? "warning" : "good"}
            />
            <StatTile
              label="Gaps"
              value={gaps.length}
              detail={gaps.map((gap) => gap.code).join(", ") || "None"}
              tone={gaps.length ? "serious" : "good"}
            />
            <StatTile
              label="Citations"
              value={uniqueCitations}
              detail={`${result.citations.length} framework references`}
            />
          </section>
          <div
            className="alignment-meter"
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(result.alignment_score)}
            aria-label={`Alignment ${formatPercent(result.alignment_score)}`}
          >
            <span style={{ width: `${Math.max(0, Math.min(100, result.alignment_score))}%` }} />
          </div>
          <p className="muted">
            Analysis for {result.subject}, Grade {result.grade_level} ·{" "}
            <StatusBadge tone={result.status === "ALIGNED" ? "good" : "warning"}>
              {humanize(result.status)}
            </StatusBadge>
          </p>
          <div className="split">
            <section className="card">
              <h2>Gaps and aligned evidence</h2>
              <h3>Gaps</h3>
              <DataTable
                columns={[
                  { key: "code", header: "Code" },
                  { key: "name", header: "Competency" },
                  { key: "reason", header: "Why it is missing" },
                ]}
                rows={gaps.map((gap) => ({
                  code: gap.code,
                  name: gap.name,
                  reason: gap.reason ?? gap.description ?? "No lesson evidence matched.",
                }))}
                rowKey={(row) => `gap-${row.code}`}
                empty="No competency gaps detected."
              />
              <h3>Aligned</h3>
              <DataTable
                columns={[
                  { key: "code", header: "Code" },
                  { key: "name", header: "Competency" },
                  { key: "keywords", header: "Lesson evidence" },
                  { key: "source", header: "Framework source" },
                ]}
                rows={aligned.map((item) => ({
                  code: item.code,
                  name: item.name,
                  keywords: item.matched_keywords.join(", ") || "—",
                  source: citationByCode.get(item.code)?.source_file ?? "—",
                }))}
                rowKey={(row) => `aligned-${row.code}`}
                empty="No aligned competencies returned."
              />
            </section>
            <section className="card">
              <h2>Graph evidence</h2>
              <GraphView
                nodes={graphNodes}
                edges={graphEdges}
                score={result.alignment_score}
              />
              <h3>Framework citations</h3>
              <DataTable
                columns={[
                  { key: "code", header: "Code" },
                  { key: "heading", header: "Strand" },
                  { key: "policy", header: "Policy" },
                  { key: "clause", header: "Clause" },
                  { key: "source", header: "Source file" },
                ]}
                rows={result.citations.map((citation) => ({
                  code: citation.standard_code ?? "—",
                  heading: citation.heading ?? "—",
                  policy: citation.policy_title ?? "—",
                  clause: citation.clause_number ?? "—",
                  source: citation.source_file ?? "—",
                }))}
                rowKey={(row, index) => `citation-${row.code}-${index}`}
                empty="No framework citations returned."
              />
            </section>
          </div>
          <section className="card">
            <h2>Enhanced lesson plan</h2>
            <div className="split lesson-sections">
              <div>
                <h3>Original lesson</h3>
                <LessonBlocks blocks={parsedPlan.original} />
              </div>
              <div>
                <h3>Generated enhancement</h3>
                {parsedPlan.enhancement.length ? (
                  <LessonBlocks blocks={parsedPlan.enhancement} />
                ) : (
                  <p className="muted">
                    No generated enhancement was returned; the original plan already
                    covers the framework evidence.
                  </p>
                )}
              </div>
            </div>
            <JsonBlock
              value={result.enhanced_lesson_plan}
              label="View raw lesson-plan text"
            />
          </section>
        </>
      ) : null}
    </div>
  );
}
