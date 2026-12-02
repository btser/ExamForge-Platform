import { describe, expect, it } from "vitest";
import {
  readTableCaptionRelation,
  type ColumnNode,
  type TableCaptionRelation,
  type TreeDoc,
} from "@/lib/docTree";
import { reconcileDoc, renderDocForEdit } from "../treeDomCodec";
import { resizeColumnsBoundary } from "../../table/resize";

const relation: TableCaptionRelation = { version: 1, source: "captionof*" };

const dataTable = (): Extract<ColumnNode["content"][number], { type: "table" }> => ({
  type: "table",
  borders: "grid",
  column_widths: ["3cm", null],
  rows: [
    [
      { content: [{ type: "text", text: "Lần đo" }] },
      { content: [{ type: "table", rows: [[{ content: [{ type: "text", text: "Header lồng" }] }]] }] },
    ],
    [
      { content: [{ type: "text", text: "1" }] },
      { content: [{ type: "math", tex: "T_2^2=1" }] },
    ],
  ],
});

const caption = (text: string): ColumnNode["content"][number] => ({
  type: "paragraph",
  align: "right",
  content: [{ type: "text", text, font_size: { name: "footnotesize", profile: "examforge-article12-v1" } }],
});

const column = (content: ColumnNode["content"], tableCaption?: TableCaptionRelation): ColumnNode => ({
  width: 0.53,
  minipage: { width: ".53\\textwidth", position: "c" },
  valign: "center",
  content,
  ...(tableCaption ? { table_caption: tableCaption } : {}),
});

const doc = (entry: ColumnNode, second?: ColumnNode): TreeDoc => ({
  type: "doc",
  content: [{ type: "columns", columns: second ? [entry, second] : [entry] }],
});

const onlyColumn = (tree: TreeDoc): ColumnNode => {
  const block = tree.content[0];
  if (block.type !== "columns") throw new Error("Expected columns");
  return block.columns[0];
};

describe("explicit table-caption relation in the rich editor", () => {
  it("validates only the supported relation and exact source shape", () => {
    const source = column([dataTable(), caption("Bảng. Kết quả")], relation);
    expect(readTableCaptionRelation(relation, source)).toEqual(relation);
    expect(() => readTableCaptionRelation({ version: 2, source: "captionof*" }, source)).toThrow();
    expect(() => readTableCaptionRelation({ ...relation, extra: true }, source)).toThrow();
    expect(() => readTableCaptionRelation(relation, column([dataTable(), caption(" ")], relation))).toThrow();
    expect(() => readTableCaptionRelation(relation, {
      ...column([dataTable(), caption("prose")], relation), minipage: undefined,
    })).toThrow();
    expect(() => readTableCaptionRelation(relation, column([caption("Bảng"), dataTable()], relation))).toThrow();
    expect(() => readTableCaptionRelation(relation, column([dataTable(), caption("x"), caption("y")], relation))).toThrow();
    expect(() => readTableCaptionRelation(relation, column([dataTable(), {
      type: "paragraph", content: [{ type: "math", tex: "x=1" }],
    }], relation))).toThrow();
  });

  it("round trips the relation while caption text is edited and the column is resized", () => {
    const sourceColumn = column([dataTable(), caption("Bảng. Kết quả ban đầu")], relation);
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(doc(sourceColumn, column([caption("Cột kế bên")], undefined)), [], false);
    const baselineTable = onlyColumn(reconcileDoc(surface, "center")).content[0];
    const editorColumn = surface.querySelector<HTMLElement>(".rle-column")!;
    expect(JSON.parse(editorColumn.dataset.tableCaption || "")).toEqual(relation);
    const captionText = editorColumn.querySelector("p span")!;
    captionText.textContent = "Bảng. Kết quả đã chỉnh sửa";
    const group = surface.querySelector<HTMLElement>(".rle-columns")!;
    group.getBoundingClientRect = () => ({ x: 0, y: 0, width: 1000, height: 100, top: 0, right: 1000, bottom: 100, left: 0, toJSON() {} });
    expect(resizeColumnsBoundary(group, 0, 20)).toBe(true);

    const savedTree = reconcileDoc(surface, "center");
    const saved = onlyColumn(savedTree);
    expect(saved.table_caption).toEqual(relation);
    expect(saved.content[0]).toEqual(baselineTable);
    expect(saved.content[1]).toMatchObject({
      type: "paragraph",
      align: "right",
      content: [{ type: "text", text: "Bảng. Kết quả đã chỉnh sửa", font_size: { name: "footnotesize", profile: "examforge-article12-v1" } }],
    });
    expect(saved.width).toBeGreaterThan(0.53);
    expect(savedTree.content[0].type === "columns" && savedTree.content[0].columns[1].width).toBeLessThan(0.53);
  });

  it("fails closed if editing removes or reorders either related block", () => {
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(doc(column([dataTable(), caption("Bảng")], relation)), [], false);
    const editorColumn = surface.querySelector<HTMLElement>(".rle-column")!;
    const table = editorColumn.querySelector("table")!;
    const paragraph = editorColumn.querySelector("p")!;
    editorColumn.insertBefore(paragraph, table);
    expect(() => reconcileDoc(surface, "center")).toThrow(/quan hệ bảng–chú thích/i);

    surface.innerHTML = renderDocForEdit(doc(column([dataTable(), caption("Bảng")], relation)), [], false);
    surface.querySelector(".rle-column p")!.remove();
    expect(() => reconcileDoc(surface, "center")).toThrow(/quan hệ bảng–chú thích/i);
  });

  it("does not infer caption semantics for a legacy table followed by prose", () => {
    const legacy = column([dataTable(), caption("Đoạn văn xuôi độc lập")]);
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(doc(legacy), [], false);
    const editorColumn = surface.querySelector<HTMLElement>(".rle-column")!;
    expect(editorColumn.hasAttribute("data-table-caption")).toBe(false);
    const saved = onlyColumn(reconcileDoc(surface, "center"));
    expect(saved.table_caption).toBeUndefined();
  });
});
