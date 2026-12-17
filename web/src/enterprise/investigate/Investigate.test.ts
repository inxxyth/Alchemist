import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { Investigate } from "./Investigate";

describe("Investigate", () => {
  it("accepts /skills slash commands from the question box", () => {
    const html = renderToStaticMarkup(createElement(Investigate, {}));
    expect(html).toContain("or type /skills");
    expect(html).toContain("ent-skill-quick-btn");
    expect(html).toContain("/skills");
  });
});
