import { buildGrid, type TableModel } from "./model";
import { readCellTexSpacing, readTableTexSpacing, tableSpacingPresentation, tableLogicalColumnCount, type TableNode } from "@/lib/docTree";

let nextCellId = 1;

/** Reapply presentation after a table command reconstructs its cell DOM. */
export function applyTableSpacingToDom(table: HTMLTableElement) {
  const rows: TableNode["rows"] = Array.from(table.rows).map((row) => Array.from(row.cells).map((cell) => ({
    content: [],
    ...(cell.colSpan > 1 ? { colspan: cell.colSpan } : {}),
    ...(cell.rowSpan > 1 ? { rowspan: cell.rowSpan } : {}),
    ...(cell.dataset.cellAlign === "l" || cell.dataset.cellAlign === "c" || cell.dataset.cellAlign === "r" ? { align: cell.dataset.cellAlign } : {}),
    ...(cell.hasAttribute("data-tex-cell-spacing") ? { tex_spacing: readCellTexSpacing(JSON.parse(cell.dataset.texCellSpacing || "null")) } : {}),
  })));
  if (!table.hasAttribute("data-tex-spacing") && !rows.some((row) => row.some((cell) => cell.tex_spacing !== undefined))) return;
  const node: TableNode = { type: "table", rows, ...(table.hasAttribute("data-tex-spacing")
    ? { tex_spacing: readTableTexSpacing(JSON.parse(table.dataset.texSpacing || "null"), tableLogicalColumnCount(rows), rows.length) } : {}) };
  const presentation = tableSpacingPresentation(node);
  if (presentation.warning) table.title = presentation.warning;
  else table.removeAttribute("title");
  Array.from(table.rows).forEach((row, y) => Array.from(row.cells).forEach((cell, x) => {
    const padding = presentation.padding?.[y][x];
    cell.style.paddingLeft = padding ? `${padding[0]}pt` : "";
    cell.style.paddingRight = padding ? `${padding[1]}pt` : "";
    const gap = presentation.rowGaps?.[y + cell.rowSpan - 1];
    cell.style.paddingBottom = gap ? `calc(var(--doc-cell-padding-bottom, 4px) + ${gap}pt)` : "";
  }));
}

export function buildDomGrid(table: HTMLTableElement) {
  const grid: Array<Array<HTMLTableCellElement | undefined>> = [];
  Array.from(table.rows).forEach((row, rowIndex) => {
    grid[rowIndex] ??= [];
    let column = 0;
    Array.from(row.cells).forEach((cell) => {
      while (grid[rowIndex][column]) column += 1;
      for (let y = rowIndex; y < rowIndex + cell.rowSpan; y += 1) {
        grid[y] ??= [];
        for (let x = column; x < column + cell.colSpan; x += 1)
          grid[y][x] = cell;
      }
      column += cell.colSpan;
    });
  });
  return grid;
}

export function tableModelFromDom(table: HTMLTableElement): TableModel {
  const grid = buildDomGrid(table);
  const seen = new Set<HTMLTableCellElement>();
  const cells: TableModel["cells"] = [];
  grid.forEach((row, rowIndex) =>
    row.forEach((cell, columnIndex) => {
      if (!cell || seen.has(cell)) return;
      seen.add(cell);
      cell.dataset.cellId ||= `rle-cell-${nextCellId++}`;
      cells.push({
        id: cell.dataset.cellId,
        row: rowIndex,
        col: columnIndex,
        rowSpan: cell.rowSpan || 1,
        colSpan: cell.colSpan || 1,
        content: cell.innerHTML,
        ...(cell.hasAttribute("data-tex-cell-spacing")
          ? { texSpacing: readCellTexSpacing(JSON.parse(cell.dataset.texCellSpacing || "null")) } : {}),
        textAlign: cell.style.textAlign || undefined,
        cellAlign: cell.dataset.cellAlign === "l" || cell.dataset.cellAlign === "c" || cell.dataset.cellAlign === "r"
          ? cell.dataset.cellAlign : undefined,
      });
    }),
  );
  return {
    cells,
    ...(table.hasAttribute("data-tex-spacing")
      ? { texSpacing: readTableTexSpacing(JSON.parse(table.dataset.texSpacing || "null"),
          Math.max(0, ...grid.map((row) => row.length)), grid.length) } : {}),
    widths: Array.from(table.querySelectorAll<HTMLElement>(":scope > colgroup > col"))
      .map((column) => column.style.width),
    rowHeights: Array.from(table.rows).map((row) => ({
      data: row.dataset.height,
      style: row.style.height,
    })),
  };
}

export function renderTableModel(table: HTMLTableElement, model: TableModel) {
  const { grid, rows, cols } = buildGrid(model);
  if (model.texSpacing) table.dataset.texSpacing = JSON.stringify(readTableTexSpacing(model.texSpacing, cols, rows));
  let colgroup = table.querySelector(":scope > colgroup");
  if (!colgroup) {
    colgroup = document.createElement("colgroup");
    table.prepend(colgroup);
  }
  colgroup.replaceChildren(
    ...Array.from({ length: cols }, (_, index) => {
      const column = document.createElement("col");
      column.style.width = model.widths?.length === cols && model.widths[index]
        ? model.widths[index]
        : table.dataset.widthMode === "auto" ? "" : `${100 / cols}%`;
      return column;
    }),
  );
  const tbody = table.tBodies[0] ?? table.createTBody();
  tbody.replaceChildren(
    ...Array.from({ length: rows }, (_, rowIndex) => {
      const row = document.createElement("tr");
      const rowHeight = model.rowHeights?.[rowIndex];
      if (rowHeight?.data) row.dataset.height = rowHeight.data;
      if (rowHeight?.style) row.style.height = rowHeight.style;
      for (let columnIndex = 0; columnIndex < cols; columnIndex += 1) {
        const cell = grid[rowIndex]?.[columnIndex];
        if (!cell || cell.row !== rowIndex || cell.col !== columnIndex)
          continue;
        const element = document.createElement("td");
        element.dataset.cellId = cell.id;
        if (cell.cellAlign) element.dataset.cellAlign = cell.cellAlign;
        if (cell.texSpacing) element.dataset.texCellSpacing = JSON.stringify(readCellTexSpacing(cell.texSpacing));
        if (table.dataset.borders === "none") element.style.border = "none";
        element.rowSpan = cell.rowSpan;
        element.colSpan = cell.colSpan;
        element.innerHTML = cell.content || "&#8203;";
        element.style.textAlign = cell.textAlign ?? "";
        row.append(element);
      }
      return row;
    }),
  );
  applyTableSpacingToDom(table);
}
