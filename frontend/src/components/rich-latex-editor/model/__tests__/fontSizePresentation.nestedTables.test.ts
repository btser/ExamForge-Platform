import { describe, expect, it } from "vitest";
import type { TreeDoc } from "@/lib/docTree";
import { treeToHtml } from "@/lib/docTree";
import { reconcileDoc, renderDocForEdit } from "../treeDomCodec";

const footnotesize = { name: "footnotesize", profile: "examforge-article12-v1" } as const;
const normalsize = { name: "normalsize", profile: "examforge-article12-v1" } as const;

const source: TreeDoc = {
  type: "doc",
  content: [
    {
      type: "paragraph",
      content: [
        { type: "text", text: "small text", font_size: footnotesize },
        { type: "math", tex: "x^2", font_size: footnotesize },
        { type: "text", text: " normal text", font_size: normalsize },
        { type: "math", tex: "y_1", font_size: normalsize },
        { type: "text", text: " unmarked" },
      ],
    },
    { type: "math_block", tex: "\\frac{a}{b}", font_size: footnotesize },
  ],
};

describe("font size presentation metadata in the rich editor", () => {
  it("round-trips explicit size metadata on text, inline math, and display math while editing text", () => {
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(source, [], false);

    const text = surface.querySelector<HTMLElement>(".rle-p [data-font-size]")!;
    const math = Array.from(surface.querySelectorAll<HTMLElement>(".rle-math"));
    const displayMath = Array.from(surface.querySelectorAll<HTMLElement>(".rle-mathblock"));
    expect(math.map((node) => node.dataset.tex)).toEqual(["x^2", "y_1"]);
    expect(math.map((node) => JSON.parse(node.dataset.fontSize || "null"))).toEqual([footnotesize, normalsize]);
    expect(displayMath).toHaveLength(1);
    expect(displayMath[0].dataset.tex).toBe("\\frac{a}{b}");
    expect(JSON.parse(displayMath[0].dataset.fontSize || "null")).toEqual(footnotesize);

    text.textContent = "edited text";
    const saved = reconcileDoc(surface, "left");
    expect(saved.content[0]).toMatchObject({
      type: "paragraph",
      content: [
        { type: "text", text: "edited text", font_size: footnotesize },
        { type: "math", tex: "x^2", font_size: footnotesize },
        { type: "text", text: " normal text", font_size: normalsize },
        { type: "math", tex: "y_1", font_size: normalsize },
        { type: "text", text: " unmarked" },
      ],
    });
    expect(saved.content[1]).toEqual(source.content[1]);

    math[0].parentElement!.appendChild(document.createTextNode(" continued"));
    const continued = reconcileDoc(surface, "left");
    expect(continued.content[0]).toMatchObject({
      content: [
        { type: "text", text: "edited text", font_size: footnotesize },
        { type: "math", tex: "x^2", font_size: footnotesize },
        { type: "text", text: " continued", font_size: footnotesize },
        { type: "text", text: " normal text", font_size: normalsize },
        { type: "math", tex: "y_1", font_size: normalsize },
        { type: "text", text: " unmarked" },
      ],
    });
  });

  it("renders size as presentation and rejects invalid DOM metadata instead of dropping it", () => {
    const html = treeToHtml(source, {});
    expect(html).toContain("font-size:10pt");
    expect(html).toContain("font-size:12pt");
    expect(html).toContain("x^2");
    expect(html).not.toContain("examforge-article12-v1");

    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(source, [], false);
    const math = surface.querySelector<HTMLElement>(".rle-math")!;
    math.dataset.fontSize = JSON.stringify({ name: "tiny", profile: "unknown-profile" });
    expect(() => reconcileDoc(surface, "left")).toThrow(/font.?size|cỡ chữ/i);

    const malformed = structuredClone(source) as TreeDoc;
    const malformedParagraph = malformed.content[0] as Extract<TreeDoc["content"][number], { type: "paragraph" }>;
    (malformedParagraph.content[0] as { font_size?: unknown }).font_size = null;
    expect(() => renderDocForEdit(malformed, [], false)).toThrow(/font.?size|cỡ chữ/i);
  });
});
