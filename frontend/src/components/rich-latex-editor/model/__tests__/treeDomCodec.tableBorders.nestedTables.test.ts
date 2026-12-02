import { describe, expect, it } from "vitest";
import type { TableNode, TreeDoc } from "@/lib/docTree";
import { reconcileDoc, renderDocForEdit } from "../treeDomCodec";

describe("table border metadata in the editor", () => {
  it("keeps an outer layout table borderless and an inner data grid bordered", () => {
    const inner: TableNode = {
      type: "table",
      borders: "grid",
      rows: [[
        { content: [{ type: "text", text: "measurement" }] },
        { content: [{ type: "text", text: "value" }] },
      ]],
    };
    const outer: TableNode = {
      type: "table",
      borders: "none",
      rows: [[{
        content: [inner],
      }, {
        content: [{ type: "text", text: "diagram" }],
      }]],
    };
    const doc: TreeDoc = { type: "doc", content: [outer] };
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(doc, [], false);
    const tables = Array.from(surface.querySelectorAll<HTMLTableElement>("table.rle-table"));
    expect(tables).toHaveLength(2);
    expect(tables[0].dataset.borders).toBe("none");
    expect(tables[1].dataset.borders).toBe("grid");

    const directCells = (table: HTMLTableElement) =>
      Array.from(table.querySelectorAll<HTMLTableCellElement>(":scope > tbody > tr > td"));
    const edges = ["Top", "Right", "Bottom", "Left"] as const;
    expect(directCells(tables[0]).every(cell =>
      edges.every(edge => getComputedStyle(cell)[`border${edge}Style`] === "none"),
    )).toBe(true);
    expect(directCells(tables[1]).every(cell =>
      edges.every(edge => getComputedStyle(cell)[`border${edge}Style`] === "solid"),
    )).toBe(true);

    const roundTrip = reconcileDoc(surface, "center");
    const outerAfter = roundTrip.content[0] as TableNode;
    const innerAfter = outerAfter.rows[0][0].content[0] as TableNode;
    expect(outerAfter.borders).toBe("none");
    expect(innerAfter.borders).toBe("grid");
  });

  it("preserves legacy editor tables as bordered grids", () => {
    const legacy: TableNode = {
      type: "table",
      rows: [[{ content: [{ type: "text", text: "legacy" }] }]],
    };
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit({ type: "doc", content: [legacy] }, [], false);
    const table = surface.querySelector<HTMLTableElement>("table.rle-table")!;
    expect(table.dataset.borders).toBe("grid");
    const roundTrip = reconcileDoc(surface, "center");
    expect((roundTrip.content[0] as TableNode).borders).toBe("grid");
  });
});
