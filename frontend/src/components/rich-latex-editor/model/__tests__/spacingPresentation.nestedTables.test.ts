import { describe, expect, it } from "vitest";
import { spacingLengthPoints, tableHorizontalPadding, tableRowGaps, verticalSpacingPoints, treeToHtml, type FontSizeMetadata, type TableNode, type TreeDoc } from "@/lib/docTree";
import { reconcileDoc, renderDocForEdit } from "../treeDomCodec";
import { deleteColumns, deleteRows, insertColumn, insertRow, mergeRect, splitCell, type TableModel } from "../../table/model";
import { pasteIntoSelection, tableSelectionClipboard } from "../../table/clipboard";
import { renderTableModel, tableModelFromDom } from "../../table/domAdapter";

const normal = { name: "normalsize", profile: "examforge-article12-v1" } as const;
const small = { name: "small", profile: "examforge-article12-v1" } as const;
const length = (tex: string, font_size: FontSizeMetadata = normal) => ({ tex, font_size });

// Cast at the test boundary so this regression can be committed alongside the
// model implementation without weakening the production TreeDoc type.
const withSpacing = (content: unknown[]): TreeDoc => ({
  type: "doc",
  content,
} as unknown as TreeDoc);

describe("TeX spacing metadata in the editor model", () => {
  it("renders supported line and row gaps without warnings and retains only source nodes after edits", () => {
    const line = [{ type: "text", text: "first" }, { type: "hard_break", spacing_after: length("0.5em", small) },
      { type: "text", text: "second" }, { type: "hard_break" }, { type: "text", text: "last" }];
    const table: TableNode = { type: "table", tex_spacing: {
      tabcolsep: length("4pt"), column_separators: [null, null], row_gaps: [length("6bp"), length("0.5em", small)],
    }, rows: [[{ content: line as TableNode["rows"][0][0]["content"] }], [{ content: [{ type: "text", text: "tail" }] }]] };
    const doc = withSpacing([table]);
    const surface = document.createElement("div");
    for (const markup of [renderDocForEdit(doc, [], false), treeToHtml(doc, {}, tex => tex)]) {
      surface.innerHTML = markup;
      expect(surface.querySelector("[title]")).toBeNull();
      expect(surface.querySelector<HTMLElement>(".doc-line-gap")?.style.height).toBe("5.5pt");
      expect(surface.querySelector("table")!.rows[0].cells[0].style.paddingBottom).toContain("6pt");
      expect(surface.querySelector("table")!.rows[1].cells[0].style.paddingBottom).toContain("5.5pt");
    }
    surface.innerHTML = renderDocForEdit(doc, [], false);
    const domTable = surface.querySelector<HTMLTableElement>("table")!;
    domTable.rows[0].cells[0].firstChild!.textContent = "edited";
    const model = tableModelFromDom(domTable);
    renderTableModel(domTable, model);
    const firstPadding = domTable.rows[0].cells[0].style.paddingBottom;
    renderTableModel(domTable, tableModelFromDom(domTable));
    expect(domTable.rows[0].cells[0].style.paddingBottom).toBe(firstPadding);
    const saved = reconcileDoc(surface, "left").content[0] as TableNode;
    expect(saved.tex_spacing).toEqual(table.tex_spacing);
    expect(saved.rows[0][0].content).toEqual([{ type: "text", text: "edited" }, ...line.slice(1)]);
    expect(saved.rows[1][0].content).toEqual(table.rows[1][0].content);
  });

  it("guards unresolved or unsafe vertical values, including a gap crossing a rowspan", () => {
    for (const tex of ["-1pt", "0.5ex"]) expect(() => verticalSpacingPoints(length(tex))).toThrow();
    expect(verticalSpacingPoints(length("0ex"))).toBe(0);
    const table: TableNode = { type: "table", rows: [
      [{ rowspan: 2, content: [{ type: "text", text: "spanning" }] }, { content: [] }],
      [{ content: [] }],
    ], tex_spacing: { tabcolsep: length("4pt"), column_separators: [null, null, null], row_gaps: [length("3pt"), null] } };
    expect(() => tableRowGaps(table)).toThrow(/rowspan/);
    expect(treeToHtml(withSpacing([table]), {})).toContain("title=");
    table.tex_spacing!.row_gaps = [null, length("3bp")];
    expect(tableRowGaps(table)).toEqual([0, 3]);
  });
  it("keeps nested table, cell-edge, row-gap, and hard-break spacing while editing cell text", () => {
    const inner = {
      type: "table",
      tex_spacing: {
        tabcolsep: length("4.5pt", small),
        column_separators: [length("0pt", small), null],
        row_gaps: [length("-0.2ex", small)],
      },
      rows: [[{
        content: [
          { type: "text", text: "inner editable" },
          { type: "hard_break", spacing_after: length("1em", small) },
          { type: "text", text: "tail" },
        ],
        tex_spacing: { left: length("-1pt", small), right: length("2pt", small) },
      }]],
    };
    const outer = {
      type: "table",
      tex_spacing: {
        tabcolsep: length("6pt"),
        column_separators: [null, length("3pt"), null],
        row_gaps: [null, length("-0.5ex")],
      },
      rows: [
        [{ content: [inner] }, { content: [{ type: "text", text: "outer right" }] }],
        [{ content: [{ type: "text", text: "outer next row" }] }, { content: [{ type: "text", text: "end" }] }],
      ],
    };
    const source = withSpacing([outer]);
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(source, [], false);

    const tables = Array.from(surface.querySelectorAll<HTMLTableElement>("table.rle-table"));
    expect(tables).toHaveLength(2);
    const br = tables[1].querySelector<HTMLBRElement>("br[data-spacing-after]");
    expect(br?.dataset.spacingAfter).toBe(JSON.stringify(length("1em", small)));

    const editableCell = tables[1].querySelector<HTMLTableCellElement>("td")!;
    const edited = editableCell.childNodes[0];
    expect(edited?.textContent).toBe("inner editable");
    edited.textContent = "edited inner";

    const saved = reconcileDoc(surface, "left") as unknown as { content: Array<Record<string, any>> };
    const outerAfter = saved.content[0];
    expect(outerAfter.tex_spacing).toEqual(outer.tex_spacing);
    expect(outerAfter.rows).toHaveLength(2);
    const innerAfter = outerAfter.rows[0][0].content[0];
    expect(innerAfter.tex_spacing).toEqual(inner.tex_spacing);
    expect(innerAfter.rows[0][0].tex_spacing).toEqual(inner.rows[0][0].tex_spacing);
    expect(innerAfter.rows[0][0].content).toEqual([
      { type: "text", text: "edited inner" },
      { type: "hard_break", spacing_after: length("1em", small) },
      { type: "text", text: "tail" },
    ]);
  });

  it("rejects malformed spacing metadata instead of silently discarding it", () => {
    const invalid = withSpacing([{
      type: "table",
      tex_spacing: {
        tabcolsep: { tex: "\\linewidth", font_size: normal },
        column_separators: [],
        row_gaps: [null],
      },
      rows: [[{ content: [{ type: "text", text: "cell" }] }]],
    }]);
    expect(() => renderDocForEdit(invalid, [], false)).toThrow(/spacing|khoảng cách|độ dài/i);
  });

  it("keeps spacing arrays aligned through row/column edits and cell merge/split", () => {
    const left = length("1pt");
    const middle = length("2pt");
    const right = length("3pt");
    const rowA = length("-0.2ex");
    const rowB = length("0.5ex");
    const model: TableModel = {
      texSpacing: {
        tabcolsep: length("4pt"),
        column_separators: [left, middle, right],
        row_gaps: [rowA, rowB],
      },
      cells: [
        { id: "a", row: 0, col: 0, rowSpan: 1, colSpan: 1, content: "a", texSpacing: { left } },
        { id: "b", row: 0, col: 1, rowSpan: 1, colSpan: 1, content: "b", texSpacing: { right } },
        { id: "c", row: 1, col: 0, rowSpan: 1, colSpan: 1, content: "c" },
        { id: "d", row: 1, col: 1, rowSpan: 1, colSpan: 1, content: "d" },
      ],
    };

    const insertedRow = insertRow(model, 1, () => "new-row-cell");
    expect(insertedRow.texSpacing?.row_gaps).toEqual([rowA, null, rowB]);
    expect(insertedRow.texSpacing?.row_gaps).toHaveLength(3);
    const removedRow = deleteRows(insertedRow, 1, 1);
    expect(removedRow.texSpacing?.row_gaps).toEqual([rowA, rowB]);

    const insertedColumn = insertColumn(model, 1, () => "new-column-cell");
    expect(insertedColumn.texSpacing?.column_separators).toHaveLength(4);
    expect(insertedColumn.texSpacing?.column_separators[0]).toEqual(left);
    expect(insertedColumn.texSpacing?.column_separators[1]).toBeNull();
    expect(insertedColumn.texSpacing?.column_separators[3]).toEqual(right);
    const removedColumn = deleteColumns(insertedColumn, 1, 1);
    expect(removedColumn.texSpacing?.column_separators).toHaveLength(3);
    expect(removedColumn.texSpacing?.column_separators[0]).toEqual(left);
    expect(removedColumn.texSpacing?.column_separators[2]).toEqual(right);

    const merged = mergeRect(model, { r0: 0, c0: 0, r1: 0, c1: 1 });
    const mergedCell = merged.model.cells.find((cell) => cell.id === merged.mergedId)!;
    expect(mergedCell.texSpacing).toEqual({ left, right });
    const split = splitCell(merged.model, mergedCell.id, 1, 2);
    expect(split.model.cells.find((cell) => cell.row === 0 && cell.col === 0)?.texSpacing).toEqual({ left });
    expect(split.model.cells.find((cell) => cell.row === 0 && cell.col === 1)?.texSpacing).toEqual({ right });

    const conflictingEdges: TableModel = {
      ...model,
      cells: model.cells.map((cell) => ({
        ...cell,
        texSpacing: { left: length(cell.id === "a" ? "5pt" : "6pt") },
      })),
    };
    expect(() => mergeRect(conflictingEdges, { r0: 0, c0: 0, r1: 1, c1: 1 }))
      .toThrow(/khoảng cách LaTeX ngoài khác nhau/i);
  });

  it("leaves legacy tables without source spacing metadata unchanged", () => {
    const legacy = withSpacing([{
      type: "table",
      borders: "grid",
      rows: [[{ content: [{ type: "text", text: "legacy" }] }]],
    }]);
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(legacy, [], false);
    const saved = reconcileDoc(surface, "left") as unknown as { content: Array<Record<string, any>> };
    expect(saved.content[0]).toEqual(legacy.content[0]);
  });

  it("renders TeX horizontal spacing in CSS points, preserves multicolumn edge ownership, and warns only for unsupported spacing", () => {
    const texPt = 72 / 72.27;
    expect(spacingLengthPoints(length("4.5pt"))).toBeCloseTo(4.5 * texPt);
    expect(spacingLengthPoints(length("4.5bp"))).toBe(4.5);
    expect(spacingLengthPoints(length("0.5em", small))).toBe(5.5);

    const sourceSpacing = {
      tabcolsep: length("4.5pt"),
      column_separators: [length("0pt"), null, length("0pt")],
      row_gaps: [null],
    };
    const table: TableNode = {
      type: "table",
      tex_spacing: sourceSpacing,
      rows: [[
        { content: [{ type: "text", text: "left" }] },
        { content: [{ type: "text", text: "right" }] },
      ]],
    };
    const expectedSep = 4.5 * texPt;
    expect(tableHorizontalPadding(table)).toEqual([[[0, expectedSep], [expectedSep, 0]]]);

    const multicolumn: TableNode = {
      ...table,
      tex_spacing: { ...sourceSpacing, column_separators: [null, null, null] },
      rows: [[
        { content: [{ type: "text", text: "A" }] },
        { content: [{ type: "text", text: "B" }], tex_spacing: { left: length("0pt") } },
      ]],
    };
    expect(tableHorizontalPadding(multicolumn)).toEqual([[[expectedSep, expectedSep], [0, expectedSep]]]);

    const rendered = treeToHtml(withSpacing([table]), {}, (tex) => tex);
    expect(rendered).toContain(`padding-left:0pt;padding-right:${expectedSep}pt`);
    expect(rendered).toContain(`padding-left:${expectedSep}pt;padding-right:0pt`);
    expect(rendered).not.toContain("title=");

    const nestedSurface = document.createElement("div");
    nestedSurface.innerHTML = renderDocForEdit(withSpacing([{
      type: "table",
      rows: [[{ content: [table] }]],
    }]), [], false);
    const nestedCells = nestedSurface.querySelectorAll("table.rle-table table.rle-table td");
    expect(nestedCells).toHaveLength(2);
    expect(nestedCells[0].getAttribute("style")).toContain(`padding-left:0pt;padding-right:${expectedSep}pt`);

    const nestedTable = nestedSurface.querySelector<HTMLTableElement>("table.rle-table table.rle-table")!;
    const updated = insertRow(tableModelFromDom(nestedTable), 1, () => "new-padding-row");
    renderTableModel(nestedTable, updated);
    expect(nestedTable.rows[1].cells[0].style.paddingLeft).toBe("0pt");
    expect(Number.parseFloat(nestedTable.rows[1].cells[0].style.paddingRight)).toBeCloseTo(expectedSep);
    expect(nestedTable.rows[1].cells[1].style.paddingRight).toBe("0pt");

    const unsupported = withSpacing([{
      ...table,
      tex_spacing: { ...sourceSpacing, tabcolsep: length("0.5ex") },
    }]);
    const unsupportedHtml = treeToHtml(unsupported, {}, (tex) => tex);
    expect(unsupportedHtml).toContain("title=");
    expect(unsupportedHtml).not.toContain("padding-left:");
  });

  it("retains spacing on a nested table through table-cell clipboard copy and paste", () => {
    const nested = {
      type: "table",
      tex_spacing: {
        tabcolsep: length("5pt"),
        column_separators: [length("0pt"), null],
        row_gaps: [length("0.25ex")],
      },
      rows: [[{ content: [{ type: "text", text: "nested payload" }] }]],
    };
    const source = withSpacing([{
      type: "table",
      rows: [[{ content: [nested] }]],
    }]);
    const sourceSurface = document.createElement("div");
    sourceSurface.innerHTML = renderDocForEdit(source, [], false);
    const sourceTable = sourceSurface.querySelector<HTMLTableElement>("table.rle-table")!;
    const selection = {
      table: sourceTable,
      rect: { r0: 0, c0: 0, r1: 0, c1: 0 },
    } as Parameters<typeof tableSelectionClipboard>[0];
    const copied = tableSelectionClipboard(selection);
    expect(copied.html).toContain("data-tex-spacing");

    const target = withSpacing([{
      type: "table",
      rows: [[{ content: [{ type: "text", text: "replace me" }] }]],
    }]);
    const targetSurface = document.createElement("div");
    targetSurface.innerHTML = renderDocForEdit(target, [], false);
    const targetSelection = {
      table: targetSurface.querySelector<HTMLTableElement>("table.rle-table")!,
      rect: { r0: 0, c0: 0, r1: 0, c1: 0 },
    } as Parameters<typeof tableSelectionClipboard>[0];
    pasteIntoSelection(targetSelection, copied.html, copied.text);
    const pasted = reconcileDoc(targetSurface, "left") as unknown as { content: Array<Record<string, any>> };
    const pastedNested = pasted.content[0].rows[0][0].content[0];
    expect(pastedNested.tex_spacing).toEqual(nested.tex_spacing);
    const pastedTable = targetSurface.querySelector<HTMLTableElement>("table.rle-table table.rle-table")!;
    expect(pastedTable.rows[0].cells[0].style.paddingLeft).toBe("0pt");
    expect(Number.parseFloat(pastedTable.rows[0].cells[0].style.paddingRight)).toBeCloseTo(5 * 72 / 72.27);
  });
});
