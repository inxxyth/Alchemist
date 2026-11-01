export type LessonBlockKind = "heading" | "paragraph" | "bullet" | "ordered";

export interface LessonBlock {
  kind: LessonBlockKind;
  text: string;
  level?: number;
}

export interface ParsedLessonPlan {
  original: LessonBlock[];
  enhancement: LessonBlock[];
}

function pushParagraph(blocks: LessonBlock[], lines: string[]): void {
  if (lines.length === 0) return;
  blocks.push({ kind: "paragraph", text: lines.join(" ").trim() });
  lines.length = 0;
}

function parseBlocks(text: string): LessonBlock[] {
  const blocks: LessonBlock[] = [];
  const paragraph: string[] = [];

  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line) {
      pushParagraph(blocks, paragraph);
      continue;
    }
    if (line === "---") continue;

    const heading = line.match(/^(#{2,6})\s+(.+)$/);
    if (heading) {
      pushParagraph(blocks, paragraph);
      blocks.push({
        kind: "heading",
        text: heading[2].trim(),
        level: heading[1].length,
      });
      continue;
    }

    const bullet = line.match(/^[•*+-]\s+(.+)$/);
    if (bullet) {
      pushParagraph(blocks, paragraph);
      blocks.push({ kind: "bullet", text: bullet[1].trim() });
      continue;
    }

    const ordered = line.match(/^\d+[.)]\s+(.+)$/);
    if (ordered) {
      pushParagraph(blocks, paragraph);
      blocks.push({ kind: "ordered", text: ordered[1].trim() });
      continue;
    }

    paragraph.push(line);
  }
  pushParagraph(blocks, paragraph);
  return blocks;
}

/**
 * The harmoniser returns the teacher's plan followed by a Markdown appendix.
 * Rendering it in one <pre> produces a wall of text; split it into addressable
 * blocks so the UI can show the original and each generated suggestion.
 */
export function parseLessonPlan(text: string): ParsedLessonPlan {
  const source = text ?? "";
  const parts = source.split(/\r?\n\s*---\s*\r?\n/);
  return {
    original: parseBlocks(parts[0] ?? ""),
    enhancement: parseBlocks(parts.slice(1).join("\n")),
  };
}
