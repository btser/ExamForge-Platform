import { describe, expect, it } from "vitest";
import type { TableNode, TreeDoc } from "@/lib/docTree";
import { reconcileDoc, renderDocForEdit } from "../treeDomCodec";

describe("TreeDoc nested table editor round trip", () => {
  it("retains nested headers, lists, minipage columns, math, images, and cell order", () => {
    const nested: TableNode = {
      type: "table",
      align: ["c", "c"],
      widths: [0.5, 0.5],
      rows: [
        [{ content: [{ type: "text", text: "measurement header" }], colspan: 2 }],
        [
          { content: [{ type: "text", text: "left value" }] },
          { content: [{ type: "math", tex: "22{,}5" }] },
        ],
      ],
    };
    const doc: TreeDoc = {
      type: "doc",
      content: [{
        type: "table",
        align: ["l"],
        widths: [1],
        rows: [[{
          content: [
            { type: "text", text: "before " },
            nested,
            {
              type: "list",
              ordered: false,
              items: [[{
                type: "paragraph",
                content: [
                  { type: "text", text: "list item " },
                  { type: "math", tex: "x^2" },
                  { type: "image_inline", figure_id: 41 },
                ],
              }]],
            },
            {
              type: "columns",
              columns: [{
                width: 0.5,
                align: "left",
                valign: "top",
                content: [{
                  type: "paragraph",
                  content: [
                    { type: "text", text: "minipage " },
                    { type: "math", tex: "y_1" },
                    { type: "image_inline", figure_id: 42 },
                  ],
                }],
              }],
            },
            { type: "text", text: " after" },
          ],
        }]] as TableNode["rows"],
      }],
    };
    const images = [
      { id: 41, storage_path: "/static/list.png", url: "/static/list.png" },
      { id: 42, storage_path: "/static/minipage.png", url: "/static/minipage.png" },
    ];

    const html = renderDocForEdit(doc, images, false);
    const surface = document.createElement("div");
    surface.innerHTML = html;
    expect(surface.querySelectorAll("table.rle-table")).toHaveLength(2);
    expect(surface.querySelector("table.rle-table td[colspan='2']")?.textContent)
      .toContain("measurement header");
    expect(surface.querySelector(".rle-list")).not.toBeNull();
    expect(surface.querySelector(".rle-columns")).not.toBeNull();
    expect(surface.querySelector(".rle-math[data-tex='22{,}5']")).not.toBeNull();
    expect(surface.querySelector(".rle-math[data-tex='x^2']")).not.toBeNull();
    expect(surface.querySelector(".rle-math[data-tex='y_1']")).not.toBeNull();
    expect(surface.querySelectorAll(".rle-imginline[data-figure-id]")).toHaveLength(2);

    const roundTrip = reconcileDoc(surface, "center");
    expect(roundTrip.content).toHaveLength(1);
    const outer = roundTrip.content[0] as TableNode;
    const cell = outer.rows[0][0];
    expect(cell.content.map((node) => node.type)).toEqual([
      "text", "table", "list", "columns", "text",
    ]);
    expect(cell.content[0]).toMatchObject({ type: "text", text: "before " });
    const nestedAfter = cell.content[1] as TableNode;
    expect(nestedAfter.rows[0][0]).toMatchObject({
      colspan: 2,
      content: [{ type: "text", text: "measurement header" }],
    });
    expect(nestedAfter.rows[1][1].content).toContainEqual({
      type: "math", tex: "22{,}5",
    });
    expect(cell.content[2]).toMatchObject({
      type: "list",
      items: [[{ type: "paragraph", content: expect.arrayContaining([
        { type: "text", text: "list item " },
        { type: "math", tex: "x^2" },
        { type: "image_inline", figure_id: 41 },
      ]) }]],
    });
    expect(cell.content[3]).toMatchObject({
      type: "columns",
      columns: [{ content: [{ type: "paragraph", content: expect.arrayContaining([
        { type: "math", tex: "y_1" },
        { type: "image_inline", figure_id: 42 },
      ]) }] }],
    });
    expect(cell.content[4]).toMatchObject({ type: "text", text: " after" });
  });
});
