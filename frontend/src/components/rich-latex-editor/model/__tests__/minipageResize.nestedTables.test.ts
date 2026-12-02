import { describe, expect, it, vi } from "vitest";
import type { ColumnNode, TableNode, TreeDoc } from "@/lib/docTree";
import { reconcileDoc, renderDocForEdit } from "../treeDomCodec";
import { observeTableColumnResize } from "../../table/resize";
import { createEditorHistory } from "../../history/editorHistory";

const rect = (left: number, top: number, width: number, height: number) => ({
  x: left, y: top, left, top, width, height, right: left + width, bottom: top + height,
  toJSON: () => ({}),
}) as DOMRect;

const availableWidth = (element: HTMLElement) => {
  const style = getComputedStyle(element);
  const size = (value: string) => Number.parseFloat(value) || 0;
  const bounds = element.getBoundingClientRect();
  return bounds.width - size(style.paddingLeft) - size(style.paddingRight)
    - size(style.borderLeftWidth) - size(style.borderRightWidth);
};

const pointer = (type: string, x: number, y = 20, pointerId = 7) => {
  const event = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperties(event, {
    clientX: { value: x }, clientY: { value: y }, pointerId: { value: pointerId },
    button: { value: 0 },
  });
  return event as PointerEvent;
};

function editor(widths = [0.3333, 0.6, 0.0667]) {
  const columns: ColumnNode[] = widths.map((width, index) => ({
    width,
    minipage: { width: `${width}\\linewidth`, position: "t" },
    content: [{ type: "paragraph", content: [{ type: "text", text: `column ${index}` }] }],
  }));
  const tree: TreeDoc = { type: "doc", content: [{ type: "columns", columns }] };
  const surface = document.createElement("div");
  surface.innerHTML = renderDocForEdit(tree, [], false);
  const group = surface.querySelector<HTMLElement>(".rle-columns")!;
  const elements = Array.from(group.querySelectorAll<HTMLElement>(":scope > .rle-column"));
  vi.spyOn(group, "getBoundingClientRect").mockReturnValue(rect(0, 0, 1000, 100));
  let left = 0;
  elements.forEach((element, index) => {
    const width = widths[index] * 1000;
    vi.spyOn(element, "getBoundingClientRect").mockReturnValue(rect(left, 0, width, 100));
    left += width;
  });
  return { surface, group, elements };
}

describe("minipage boundary drag interactions", () => {
  it("commits once for a completed resize, while hover and no-op gestures do not commit", () => {
    const { surface, elements } = editor();
    elements[0].dataset.minipage = JSON.stringify({ width: ".3333\\textwidth", position: "t" });
    const originalHtml = surface.innerHTML;
    const history = createEditorHistory(surface, () => null, () => {});
    const onCommit = vi.fn((html: string) => history.snapshot("resize columns", html));
    const cleanup = observeTableColumnResize(surface, onCommit);

    surface.dispatchEvent(pointer("pointermove", 333.3));
    expect(elements[0].hasAttribute("data-rle-column-boundary")).toBe(true);
    expect(surface.hasAttribute("data-rle-column-resize")).toBe(true);
    expect(onCommit).not.toHaveBeenCalled();
    surface.dispatchEvent(new Event("pointerleave", { bubbles: true }));
    expect(elements[0].hasAttribute("data-rle-column-boundary")).toBe(false);

    elements[0].dispatchEvent(pointer("pointerdown", 333.3));
    window.dispatchEvent(pointer("pointerup", 333.3));
    expect(onCommit).not.toHaveBeenCalled();

    elements[0].dispatchEvent(pointer("pointerdown", 333.3));
    window.dispatchEvent(pointer("pointermove", 400));
    window.dispatchEvent(pointer("pointermove", 333.3));
    window.dispatchEvent(pointer("pointerup", 333.3));
    expect(onCommit).not.toHaveBeenCalled();
    expect(surface.innerHTML).toBe(originalHtml);
    const noOpSaved = reconcileDoc(surface, "center").content[0] as Extract<TreeDoc["content"][number], { type: "columns" }>;
    expect(noOpSaved.columns[0].minipage).toEqual({ width: ".3333\\textwidth", position: "t" });

    elements[0].dispatchEvent(pointer("pointerdown", 333.3));
    window.dispatchEvent(pointer("pointermove", 400));
    window.dispatchEvent(pointer("pointerup", 400));
    expect(onCommit).toHaveBeenCalledTimes(1);
    expect(onCommit.mock.calls[0][0]).not.toContain("data-rle-column-boundary");
    const resizedWidths = elements.map((element) => element.dataset.width);
    expect(resizedWidths[0]).not.toBe("0.3333");
    expect(history.undo()).toBe(true);
    expect(surface.innerHTML).toBe(originalHtml);
    const undoSaved = reconcileDoc(surface, "center").content[0] as Extract<TreeDoc["content"][number], { type: "columns" }>;
    expect(undoSaved.columns[0]).toMatchObject({
      width: 0.3333, minipage: { width: ".3333\\textwidth", position: "t" },
    });
    expect(history.redo()).toBe(true);
    expect(Array.from(surface.querySelectorAll<HTMLElement>(":scope > .rle-columns > .rle-column"))
      .map((element) => element.dataset.width)).toEqual(resizedWidths);
    expect(surface.hasAttribute("data-rle-column-resize")).toBe(false);
    expect(elements[0].hasAttribute("data-rle-column-boundary")).toBe(false);
    cleanup();
  });

  it("rolls back cancel, lost capture, and observer cleanup without commit or stale markers", () => {
    for (const cancelKind of ["pointercancel", "lostpointercapture", "cleanup"] as const) {
      const { surface, elements } = editor();
      const originalWidths = elements.map((element) => element.dataset.width);
      const originalHtml = surface.innerHTML;
      const onCommit = vi.fn();
      const cleanup = observeTableColumnResize(surface, onCommit);
      elements[0].dispatchEvent(pointer("pointerdown", 333.3));
      window.dispatchEvent(pointer("pointermove", 400));
      expect(elements[0].dataset.width).not.toBe(originalWidths[0]);

      if (cancelKind === "pointercancel") {
        window.dispatchEvent(pointer("pointercancel", 400));
      } else if (cancelKind === "lostpointercapture") {
        elements[0].dispatchEvent(pointer("lostpointercapture", 400));
      } else {
        cleanup();
      }

      expect(elements.map((element) => element.dataset.width)).toEqual(originalWidths);
      expect(surface.innerHTML).toBe(originalHtml);
      expect(surface.hasAttribute("data-rle-column-resize")).toBe(false);
      expect(elements.every((element) => !element.hasAttribute("data-rle-column-boundary"))).toBe(true);
      expect(onCommit).not.toHaveBeenCalled();
      if (cancelKind !== "cleanup") cleanup();
    }
  });

  it("tracks clamped movement from the pointer and restores clean state at a narrow edge", () => {
    const { surface, group, elements } = editor([0.1, 0.2, 0.7]);
    const onCommit = vi.fn();
    const cleanup = observeTableColumnResize(surface, onCommit);
    const available = availableWidth(group);
    const minimumPointerX = 100 - 0.05 * available;
    elements[0].dispatchEvent(pointer("pointerdown", 100));
    window.dispatchEvent(pointer("pointermove", minimumPointerX - 1000));
    expect(Number(elements[0].dataset.width)).toBeCloseTo(0.05, 6);
    window.dispatchEvent(pointer("pointermove", minimumPointerX - 1));
    expect(Number(elements[0].dataset.width)).toBeCloseTo(0.05, 6);
    window.dispatchEvent(pointer("pointermove", minimumPointerX + 10));
    expect(Number(elements[0].dataset.width)).toBeCloseTo(0.05 + 10 / available, 6);
    window.dispatchEvent(pointer("pointerup", minimumPointerX + 10));
    expect(onCommit).toHaveBeenCalledTimes(1);
    expect(surface.hasAttribute("data-rle-column-resize")).toBe(false);
    expect(elements[0].hasAttribute("data-rle-column-boundary")).toBe(false);
    cleanup();
  });

  it("gives nested table boundaries priority and still allows columns inside a table to resize", () => {
    const nestedTable: TableNode = {
      type: "table", widths: [0.5, 0.5], rows: [[
        { content: [{ type: "text", text: "table left" }] },
        { content: [{ type: "text", text: "table right" }] },
      ]],
    };
    const parentColumns: TreeDoc = { type: "doc", content: [{
      type: "columns", columns: [
        { width: 0.5, content: [nestedTable] },
        { width: 0.5, content: [{ type: "paragraph", content: [{ type: "text", text: "outside" }] }] },
      ],
    }] };
    const tableSurface = document.createElement("div");
    tableSurface.innerHTML = renderDocForEdit(parentColumns, [], false);
    const outerGroup = tableSurface.querySelector<HTMLElement>(".rle-columns")!;
    const outerColumns = Array.from(outerGroup.querySelectorAll<HTMLElement>(":scope > .rle-column"));
    vi.spyOn(outerGroup, "getBoundingClientRect").mockReturnValue(rect(0, 0, 1000, 100));
    vi.spyOn(outerColumns[0], "getBoundingClientRect").mockReturnValue(rect(0, 0, 500, 100));
    vi.spyOn(outerColumns[1], "getBoundingClientRect").mockReturnValue(rect(500, 0, 500, 100));
    const table = tableSurface.querySelector<HTMLTableElement>("table.rle-table")!;
    const cells = Array.from(table.querySelectorAll<HTMLTableCellElement>("td"));
    vi.spyOn(table, "getBoundingClientRect").mockReturnValue(rect(20, 0, 400, 80));
    vi.spyOn(cells[0], "getBoundingClientRect").mockReturnValue(rect(20, 0, 200, 80));
    vi.spyOn(cells[1], "getBoundingClientRect").mockReturnValue(rect(220, 0, 200, 80));
    const tableCols = Array.from(table.querySelectorAll<HTMLTableColElement>(":scope > colgroup > col"));
    vi.spyOn(tableCols[0], "getBoundingClientRect").mockReturnValue(rect(20, 0, 200, 80));
    vi.spyOn(tableCols[1], "getBoundingClientRect").mockReturnValue(rect(220, 0, 200, 80));

    const onCommit = vi.fn();
    const cleanupTable = observeTableColumnResize(tableSurface, onCommit);
    cells[0].dispatchEvent(pointer("pointerdown", 220));
    window.dispatchEvent(pointer("pointermove", 250));
    window.dispatchEvent(pointer("pointerup", 250));
    expect(tableCols[0].style.width).toBe("57.5%");
    expect(outerColumns.map((element) => element.dataset.width)).toEqual(["0.5", "0.5"]);
    expect(onCommit).toHaveBeenCalledTimes(1);
    cleanupTable();

    const nestedColumns: TreeDoc = { type: "doc", content: [{
      type: "table", rows: [[{ content: [{
        type: "columns", columns: [
          { width: 0.4, content: [{ type: "paragraph", content: [{ type: "text", text: "nested left" }] }] },
          { width: 0.6, content: [{ type: "paragraph", content: [{ type: "text", text: "nested right" }] }] },
        ],
      }] }]],
    }] };
    const nestedSurface = document.createElement("div");
    nestedSurface.innerHTML = renderDocForEdit(nestedColumns, [], false);
    const hostTable = nestedSurface.querySelector<HTMLTableElement>("table.rle-table")!;
    vi.spyOn(hostTable, "getBoundingClientRect").mockReturnValue(rect(0, 0, 300, 100));
    const hostCell = hostTable.querySelector<HTMLTableCellElement>("td")!;
    vi.spyOn(hostCell, "getBoundingClientRect").mockReturnValue(rect(0, 0, 300, 100));
    const innerGroup = nestedSurface.querySelector<HTMLElement>(".rle-columns")!;
    const innerColumns = Array.from(innerGroup.querySelectorAll<HTMLElement>(":scope > .rle-column"));
    vi.spyOn(innerGroup, "getBoundingClientRect").mockReturnValue(rect(0, 0, 300, 100));
    vi.spyOn(innerColumns[0], "getBoundingClientRect").mockReturnValue(rect(0, 0, 120, 100));
    vi.spyOn(innerColumns[1], "getBoundingClientRect").mockReturnValue(rect(120, 0, 180, 100));
    const expectedInnerLeft = 0.4 + 30 / availableWidth(innerGroup);

    const nestedCommit = vi.fn();
    const cleanupNested = observeTableColumnResize(nestedSurface, nestedCommit);
    innerColumns[0].dispatchEvent(pointer("pointerdown", 120));
    window.dispatchEvent(pointer("pointermove", 150));
    window.dispatchEvent(pointer("pointerup", 150));
    const saved = reconcileDoc(nestedSurface, "center").content[0] as TableNode;
    const savedGroup = saved.rows[0][0].content[0] as Extract<TreeDoc["content"][number], { type: "columns" }>;
    expect(savedGroup.columns[0].width).toBeCloseTo(expectedInnerLeft, 6);
    expect(savedGroup.columns[1].width).toBeCloseTo(1 - expectedInnerLeft, 6);
    expect(nestedCommit).toHaveBeenCalledTimes(1);
    cleanupNested();
  });
});
