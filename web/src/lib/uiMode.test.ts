import { describe, expect, it } from "vitest";
import { parseUiMode } from "./uiMode";

describe("parseUiMode", () => {
  it("defaults to simple", () => {
    expect(parseUiMode(null)).toBe("simple");
    expect(parseUiMode(undefined)).toBe("simple");
    expect(parseUiMode("")).toBe("simple");
    expect(parseUiMode("anything-else")).toBe("simple");
  });

  it("accepts only the explicit expert value", () => {
    expect(parseUiMode("expert")).toBe("expert");
    expect(parseUiMode("simple")).toBe("simple");
  });
});
