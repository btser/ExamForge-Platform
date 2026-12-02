import { describe, expect, it, vi } from "vitest";
import type { TableNode, TreeDoc } from "@/lib/docTree";
import { reconcileDoc, renderDocForEdit } from "../treeDomCodec";
import { resizeTableBoundary } from "../../table/resize";
import { renderTableModel, tableModelFromDom } from "../../table/domAdapter";
import { treeToHtml } from "@/lib/docTree";
import { applyAlignment } from "../../formatting/commands";
import { singleCellSelection } from "../../table/selection";

describe("LaTeX table width metadata in the editor", () => {
  it("preserves natural and fixed content boxes through edit commands and warns about unresolved relative widths", () => {
    const node: TableNode = { type: "table", column_widths: ["3cm", null], rows: [[
      { content: [{ type: "text", text: "editable" }] },
      { content: [{ type: "text", text: "Cốc (1)" }] },
    ]] };
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit({ type: "doc", content: [node] }, [], false);
    const table = surface.querySelector<HTMLTableElement>("table")!;
    expect(table.rows[0].cells[1].style.whiteSpace).toBe("nowrap");
    table.querySelector<HTMLElement>(".doc-cell-fixed")!.textContent = "changed";
    renderTableModel(table, tableModelFromDom(table));
    const saved = reconcileDoc(surface, "center").content[0] as TableNode;
    expect(saved.widths).toBeUndefined();
    expect(saved.column_widths).toEqual(node.column_widths);
    expect(saved.rows[0][0].content).toEqual([{ type: "text", text: "changed" }]);
    const relative = { ...node, column_widths: [String.raw`0.5\linewidth`, null] };
    for (const markup of [renderDocForEdit({ type: "doc", content: [relative] }, [], false),
      treeToHtml({ type: "doc", content: [relative] }, {})]) {
      surface.innerHTML = markup;
      expect(surface.querySelector("table")!.title).toContain("chưa mô phỏng");
      expect(surface.querySelector<HTMLElement>("col")!.style.width).toBe("");
    }
  });
  it("uses logical columns after a rowspan in editor and preview", () => {
    const doc: TreeDoc = { type: "doc", content: [{
      type: "table", align: ["l", "c", "r"], rows: [
        [{ rowspan: 2, content: [{ type: "text", text: "A" }] },
         { content: [{ type: "text", text: "B" }] },
         { content: [{ type: "text", text: "C" }] }],
        [{ content: [{ type: "text", text: "D" }] },
         { content: [{ type: "text", text: "E" }] }],
      ],
    }] };
    for (const html of [renderDocForEdit(doc, [], false), treeToHtml(doc, {})]) {
      const surface = document.createElement("div");
      surface.innerHTML = html;
      const cells = surface.querySelector<HTMLTableElement>("table")!.rows[1].cells;
      expect(Array.from(cells, cell => cell.style.textAlign)).toEqual(["center", "right"]);
    }
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(doc, [], false);
    expect((reconcileDoc(surface, "center").content[0] as TableNode).align).toEqual(["l", "c", "r"]);
  });

  it("saves an alignment edit to one ordinary cell without changing its column", () => {
    for (const selectedRow of [0, 1]) {
      const surface = document.createElement("div");
      surface.innerHTML = renderDocForEdit({ type: "doc", content: [{
        type: "table", align: ["c"], rows: [
          [{ content: [{ type: "text", text: "first" }] }],
          [{ content: [{ type: "text", text: "second" }] }],
        ],
      }] }, [], false);
      const table = surface.querySelector<HTMLTableElement>("table")!;
      applyAlignment("right", singleCellSelection(table, table.rows[selectedRow].cells[0]));
      const saved = reconcileDoc(surface, "center").content[0] as TableNode;
      expect(saved.align).toEqual(["c"]);
      expect(saved.rows[selectedRow][0].align).toBe("r");
      expect(saved.rows[1 - selectedRow][0].align).toBeUndefined();
    }
  });

  it("keeps narrow adjacent columns positive when resizing", () => {
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit({ type: "doc", content: [{
      type: "table", widths: [0.02, 0.02, 0.96],
      rows: [["a", "b", "c"].map(text => ({ content: [{ type: "text", text }] }))],
    }] }, [], false);
    const table = surface.querySelector<HTMLTableElement>("table.rle-table")!;
    vi.spyOn(table, "getBoundingClientRect").mockReturnValue({
      x: 0, y: 0, width: 400, height: 80, top: 0, right: 400, bottom: 80,
      left: 0, toJSON: () => ({}),
    });
    for (const delta of [-400, 400]) {
      expect(resizeTableBoundary(table, 0, delta)).toBe(true);
      const widths = (reconcileDoc(surface, "center").content[0] as TableNode).widths!;
      expect(widths.every(width => width > 0)).toBe(true);
      expect(widths.reduce((sum, width) => sum + width, 0)).toBeCloseTo(1);
      expect(widths[0] + widths[1]).toBeCloseTo(0.04);
      expect(widths[2]).toBeCloseTo(0.96);
    }
  });

  it("preserves source dimensions through an unmodified nested-table round trip", () => {
    const child: TableNode = {
      type: "table",
      align: ["l", "c"],
      column_widths: ["3cm", null],
      rows: [[
        { content: [{ type: "text", text: "temperature" }] },
        { content: [{ type: "math", tex: "22{,}5" }] },
      ]],
    };
    const doc: TreeDoc = {
      type: "doc",
      content: [{
        type: "table",
        align: ["l"],
        column_widths: [null],
        rows: [[{
          content: [
            { type: "text", text: "before " },
            child,
            { type: "text", text: " after" },
          ],
        }]],
      } as TableNode],
    };

    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(doc, [], false);
    const tables = Array.from(surface.querySelectorAll<HTMLTableElement>("table.rle-table"));
    expect(tables).toHaveLength(2);
    expect(tables[1].dataset.sourceColumnWidths).toBe(JSON.stringify(["3cm", null]));
    expect(tables[1].querySelector<HTMLTableColElement>(":scope > colgroup > col")?.style.width).toBe("");
    expect(tables[1].querySelector<HTMLElement>(".doc-cell-fixed")?.style.width).toBe("3cm");
    expect(tables[1].style.tableLayout).toBe("auto");

    const roundTrip = reconcileDoc(surface, "center");
    const outer = roundTrip.content[0] as TableNode;
    const childAfter = outer.rows[0][0].content[1] as TableNode;
    expect(childAfter.column_widths).toEqual(["3cm", null]);
    expect(childAfter.widths).toBeUndefined();
  });

  it("turns a user resize into a manual override while retaining source dimensions", () => {
    const tableNode: TableNode = {
      type: "table",
      column_widths: ["3cm", null],
      rows: [[
        { content: [{ type: "text", text: "fixed source width" }] },
        { content: [{ type: "text", text: "automatic source width" }] },
      ]],
    };
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit({ type: "doc", content: [tableNode] }, [], false);
    const table = surface.querySelector<HTMLTableElement>("table.rle-table");
    expect(table).not.toBeNull();
    vi.spyOn(table!, "getBoundingClientRect").mockReturnValue({
      x: 0, y: 0, width: 400, height: 80, top: 0, right: 400, bottom: 80,
      left: 0, toJSON: () => ({}),
    });

    expect(resizeTableBoundary(table!, 0, 40)).toBe(true);
    const roundTrip = reconcileDoc(surface, "center");
    const resized = roundTrip.content[0] as TableNode;
    expect(resized.widths).toBeDefined();
    expect(resized.widths?.[0]).toBeGreaterThan(0.5);
    expect(resized.widths?.[1]).toBeLessThan(0.5);
    expect(resized.column_widths).toEqual(["3cm", null]);
  });

  it("round trips a multicolumn alignment override independently of column defaults", () => {
    const tableNode: TableNode = {
      type: "table",
      align: ["r", "l", "c"],
      rows: [
        [
          { align: "c", colspan: 2, content: [{ type: "text", text: "merged header" }] },
          { content: [{ type: "text", text: "third header" }] },
        ],
        ["right", "left", "center"].map(text => ({
          content: [{ type: "text", text }],
        })),
      ],
    };
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit({ type: "doc", content: [tableNode] }, [], false);
    const table = surface.querySelector<HTMLTableElement>("table.rle-table")!;
    const merged = table.rows[0].cells[0];
    expect(merged.dataset.cellAlign).toBe("c");
    expect(merged.style.textAlign).toBe("center");

    const roundTrip = reconcileDoc(surface, "center").content[0] as TableNode;
    expect(roundTrip.align).toEqual(["r", "l", "c"]);
    expect(roundTrip.rows[0][0].align).toBe("c");
    expect(roundTrip.rows[0][0].colspan).toBe(2);
  });

  it("preserves merged-cell alignment and borderless layout through table model edits", () => {
    const tableNode: TableNode = {
      type: "table",
      align: ["r", "l", "c"],
      borders: "none",
      rows: [
        [
          { align: "c", colspan: 2, content: [{ type: "text", text: "merged header" }] },
          { content: [{ type: "text", text: "third header" }] },
        ],
        ["right", "left", "center"].map(text => ({
          content: [{ type: "text", text }],
        })),
      ],
    };
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit({ type: "doc", content: [tableNode] }, [], false);
    const table = surface.querySelector<HTMLTableElement>("table.rle-table")!;

    const editedModel = tableModelFromDom(table);
    renderTableModel(table, editedModel);

    expect(table.dataset.borders).toBe("none");
    const merged = table.rows[0].cells[0];
    expect(merged.dataset.cellAlign).toBe("c");
    expect(merged.style.textAlign).toBe("center");
    for (const edge of ["Top", "Right", "Bottom", "Left"] as const) {
      expect(getComputedStyle(merged)[`border${edge}Style`]).toBe("none");
    }

    // A user edit to the actual cell style should replace the source override.
    merged.style.textAlign = "left";
    const roundTrip = reconcileDoc(surface, "center").content[0] as TableNode;
    expect(roundTrip.borders).toBe("none");
    expect(roundTrip.rows[0][0].align).toBe("l");
    expect(roundTrip.align).toEqual(["r", "l", "c"]);
  });
});
