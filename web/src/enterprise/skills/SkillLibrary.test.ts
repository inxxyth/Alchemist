import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { SkillLibrary } from "./SkillLibrary";

describe("SkillLibrary", () => {
  it("is a live registry view rather than a static draft fixture", () => {
    const html = renderToStaticMarkup(createElement(SkillLibrary, {}));
    expect(html).toContain("live registered skills");
    expect(html).toContain("Loading the live skill registry");
    expect(html).not.toContain(
      "Nothing is sent, changed, activated or scheduled from this screen.",
    );
  });
});
