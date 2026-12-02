import { describe, expect, it, vi } from "vitest";
import type { ColumnNode, TreeDoc } from "@/lib/docTree";
import { minipagePresentationWarning, readMinipageMetadata, treeToHtml } from "@/lib/docTree";
import { reconcileDoc, renderDocForEdit } from "../treeDomCodec";
import { resizeColumnsBoundary } from "../../table/resize";

const column = (
  width: number,
  minipage: ColumnNode["minipage"],
  text: string,
  valign?: ColumnNode["valign"],
): ColumnNode => ({
  width,
  minipage,
  ...(valign ? { valign } : {}),
  content: [{ type: "paragraph", content: [{ type: "text", text }] }],
});

const doc = (columns: ColumnNode[]): TreeDoc => ({
  type: "doc",
  content: [{ type: "columns", columns }],
});

const bounds = (left: number, top: number, width: number, height: number) => ({
  x: left, y: top, left, top, width, height, right: left + width, bottom: top + height,
  toJSON: () => ({}),
}) as DOMRect;

const availableWidth = (element: HTMLElement) => {
  const style = getComputedStyle(element);
  const size = (value: string) => Number.parseFloat(value) || 0;
  const rect = element.getBoundingClientRect();
  return rect.width - size(style.paddingLeft) - size(style.paddingRight)
    - size(style.borderLeftWidth) - size(style.borderRightWidth);
};

describe("minipage presentation metadata in the rich editor", () => {
  it("validates slot chains, preserves empty slots, and rejects delimiter injection", () => {
    expect(readMinipageMetadata({ width: ".35\\textwidth", position: "c" }, 0.35)).toEqual({
      width: ".35\\textwidth", position: "c",
    });
    expect(readMinipageMetadata({
      width: ".5\\linewidth", position: "t", height: "", inner_position: "b",
    }, 0.5)).toEqual({ width: ".5\\linewidth", position: "t", height: "", inner_position: "b" });
    expect(() => readMinipageMetadata({ width: ".5\\linewidth", inner_position: "b" }, 0.5)).toThrow();
    expect(() => readMinipageMetadata({ width: ".5\\linewidth", position: "t", height: "2cm" }, 0.4)).toThrow();
    expect(() => readMinipageMetadata({ width: ".5\\linewidth", position: "t][3cm" }, 0.5)).toThrow();
    expect(() => readMinipageMetadata({ width: ".5\\linewidth", position: "t", height: "2cm][b" }, 0.5)).toThrow();
    expect(() => readMinipageMetadata({ width: ".5\\linewidth}junk" }, 0.5)).toThrow();
  });

  it("preserves unedited source-width spelling while edited text reconciles with metadata intact", () => {
    const source: TreeDoc = doc([
      column(0.3333, { width: ".3333\\textwidth", position: "c" }, "before edit", "center"),
      column(0.6667, { width: ".6667\\linewidth" }, "second column"),
    ]);
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(source, [], false);
    const columns = Array.from(surface.querySelectorAll<HTMLElement>(":scope > .rle-columns > .rle-column"));
    expect(columns).toHaveLength(2);
    expect(surface.querySelector(".rle-column-head, .rle-column-width, input")).toBeNull();
    expect(JSON.parse(columns[0].dataset.minipage || "")).toEqual(source.content[0].type === "columns"
      ? source.content[0].columns[0].minipage : undefined);
    expect(columns[0].querySelector(".rle-p")?.textContent).toBe("before edit");
    expect(columns[1].hasAttribute("data-minipage")).toBe(true);

    columns[0].querySelector<HTMLElement>(".rle-p")!.textContent = "edited text";
    const saved = reconcileDoc(surface, "center").content[0] as Extract<TreeDoc["content"][number], { type: "columns" }>;
    expect(saved.columns[0].content[0]).toMatchObject({
      type: "paragraph", content: [{ type: "text", text: "edited text" }],
    });
    expect(saved.columns[0].minipage).toEqual({ width: ".3333\\textwidth", position: "c" });
    expect(saved.columns[1].minipage).toEqual({ width: ".6667\\linewidth" });
  });

  it("drags an adjacent pair without normalizing the group and updates only touched metadata", () => {
    const source = doc([
      column(0.3333, {
        width: ".3333\\textwidth", position: "t", height: "2cm", inner_position: "b",
      }, "first"),
      column(0.6, { width: ".6\\linewidth", position: "c" }, "second", "center"),
      column(0.0667, { width: ".0667\\textwidth", position: "b" }, "third", "bottom"),
    ]);
    (source.content[0] as any).gap = 0.025;
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(source, [], false);
    const group = surface.querySelector<HTMLElement>(".rle-columns")!;
    const columnElements = Array.from(group.querySelectorAll<HTMLElement>(":scope > .rle-column"));

    expect(surface.querySelector(".rle-column-head, .rle-column-width, input")).toBeNull();
    expect(columnElements.map((element) => Number(element.dataset.width))).toEqual([0.3333, 0.6, 0.0667]);
    expect(group.dataset.gap).toBe("0.025");
    vi.spyOn(group, "getBoundingClientRect").mockReturnValue(bounds(0, 0, 1000, 100));
    [333.3, 600, 66.7].reduce((left, width, index) => {
      vi.spyOn(columnElements[index], "getBoundingClientRect").mockReturnValue(bounds(left, 0, width, 100));
      return left + width;
    }, 0);
    const initialPair = 0.3333 + 0.6;
    const expectedLeft = 0.3333 + 80 / availableWidth(group);
    expect(resizeColumnsBoundary(group, 0, 80)).toBe(true);

    const saved = reconcileDoc(surface, "center").content[0] as Extract<TreeDoc["content"][number], { type: "columns" }>;
    expect(saved.columns[0].width).toBeCloseTo(expectedLeft, 6);
    expect(saved.columns[1].width).toBeCloseTo(initialPair - expectedLeft, 6);
    expect(saved.columns[2].width).toBeCloseTo(0.0667, 4);
    expect(saved.columns[0].width + saved.columns[1].width).toBeCloseTo(0.9333, 4);
    expect(saved.gap).toBe(0.025);
    expect(saved.columns[0].minipage).toMatchObject({ position: "t", height: "2cm", inner_position: "b" });
    expect(Number.parseFloat(saved.columns[0].minipage!.width)).toBeCloseTo(expectedLeft, 6);
    expect(saved.columns[0].minipage!.width).toMatch(/\\linewidth$/);
    expect(saved.columns[1].minipage).toMatchObject({ position: "c" });
    expect(Number.parseFloat(saved.columns[1].minipage!.width)).toBeCloseTo(initialPair - expectedLeft, 6);
    expect(saved.columns[1].minipage!.width).toMatch(/\\linewidth$/);
    expect(saved.columns[2].minipage).toEqual({ width: ".0667\\textwidth", position: "b" });

    const legacySurface = document.createElement("div");
    legacySurface.innerHTML = renderDocForEdit(doc([
      column(0.4, undefined, "legacy first"), column(0.6, undefined, "legacy second"),
    ]), [], false);
    const legacyGroup = legacySurface.querySelector<HTMLElement>(".rle-columns")!;
    vi.spyOn(legacyGroup, "getBoundingClientRect").mockReturnValue(bounds(0, 0, 1000, 100));
    expect(resizeColumnsBoundary(legacyGroup, 0, 50)).toBe(true);
    const legacySaved = reconcileDoc(legacySurface, "center").content[0] as Extract<TreeDoc["content"][number], { type: "columns" }>;
    expect(legacySaved.columns.every((entry) => entry.minipage === undefined)).toBe(true);
  });

  it("fails closed on invalid persisted metadata instead of dropping it", () => {
    const source = doc([column(0.3333, { width: ".3333\\textwidth", position: "t" }, "body")]);
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(source, [], false);
    const columnElement = surface.querySelector<HTMLElement>(".rle-column")!;
    columnElement.dataset.minipage = "{";
    expect(() => reconcileDoc(surface, "center")).toThrow(/metadata minipage/i);
    columnElement.dataset.minipage = JSON.stringify({ width: ".3333\\textwidth", position: "t][3cm" });
    expect(() => reconcileDoc(surface, "center")).toThrow();
  });

  it("shows a scoped warning for unsupported or legacy presentation metadata", () => {
    const unsupported = column(0.5, {
      width: ".5\\linewidth", position: "t", height: "2cm", inner_position: "b",
    }, "unsupported layout");
    const supported = column(0.5, { width: ".5\\textwidth", position: "t" }, "supported layout");
    const legacy: ColumnNode = { width: 0.5, content: [{ type: "paragraph", content: [{ type: "text", text: "legacy" }] }] };
    const inconsistent = { ...column(0.5, { width: ".5\\linewidth", position: "t" }, "inconsistent"), valign: "bottom" as const };

    expect(minipagePresentationWarning(unsupported)).toMatch(/chưa hỗ trợ/i);
    expect(minipagePresentationWarning(supported)).toBeUndefined();
    expect(minipagePresentationWarning(legacy)).toBeUndefined();
    expect(minipagePresentationWarning(inconsistent)).toMatch(/không hợp lệ/i);
    const html = treeToHtml(doc([unsupported, supported, legacy, inconsistent]), {});
    expect(html.match(/data-minipage-unsupported="true"/g)).toHaveLength(2);
    expect(html).toContain("unsupported layout");
    expect(html).toContain("supported layout");
    expect(html).toContain("legacy");

    const legacySurface = document.createElement("div");
    legacySurface.innerHTML = renderDocForEdit(doc([legacy]), [], false);
    expect(legacySurface.querySelector(".rle-column")?.hasAttribute("data-minipage")).toBe(false);
    const legacySaved = reconcileDoc(legacySurface, "center").content[0] as any;
    expect(legacySaved.columns[0].minipage).toBeUndefined();
  });
});
