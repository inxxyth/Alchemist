/**
 * Presentation-only detail level. A boolean preference, never a permission.
 * Kept pure so the node-env Vitest suite can pin the default.
 */
export type UiMode = "simple" | "expert";

export function parseUiMode(value: string | null | undefined): UiMode {
  return value === "expert" ? "expert" : "simple";
}
