import { readMinipageMetadata, type MinipageMetadata } from "@/lib/docTree";
import { buildDomGrid } from "./domAdapter";

function readColumns(group: HTMLElement) {
  const columns = Array.from(group.querySelectorAll<HTMLElement>(":scope > .rle-column"));
  const widths = columns.map((column) => Number(column.dataset.width));
  if (widths.some((width) => !Number.isFinite(width) || width <= 0)) throw new Error("Tỷ lệ cột không hợp lệ");
  const metadata = columns.map((column, index): MinipageMetadata | undefined => {
    if (!column.hasAttribute("data-minipage")) return undefined;
    let raw: unknown;
    try { raw = JSON.parse(column.dataset.minipage || ""); }
    catch { throw new Error("Metadata minipage trong editor không hợp lệ"); }
    return readMinipageMetadata(raw, widths[index], column.dataset.valign || "top");
  });
  return { columns, widths, metadata };
}

/** Resize one adjacent pair in the existing content-width coordinate system. */
export function resizeColumnsBoundary(group: HTMLElement, leftColumn: number, deltaPixels: number): boolean {
  const { columns, widths, metadata } = readColumns(group);
  if (!Number.isInteger(leftColumn) || leftColumn < 0 || leftColumn >= columns.length - 1 || !Number.isFinite(deltaPixels)) return false;
  const style = getComputedStyle(group);
  const size = (value: string) => Number.parseFloat(value) || 0;
  const available = group.getBoundingClientRect().width
    - size(style.paddingLeft) - size(style.paddingRight) - size(style.borderLeftWidth) - size(style.borderRightWidth);
  if (!Number.isFinite(available) || available <= 0 || deltaPixels === 0) return false;
  const left = widths[leftColumn], right = widths[leftColumn + 1], pair = left + right;
  if (!Number.isFinite(pair)) throw new Error("Tổng tỷ lệ cột không hợp lệ");
  // Respect already narrow source tracks; a first drag must not enlarge them.
  const minimum = Math.min(0.05, left, right, pair / 4);
  if (minimum <= 0) return false;
  const nextLeft = Math.max(minimum, Math.min(pair - minimum, left + deltaPixels / available));
  if (Math.abs(nextLeft - left) < 1e-12) return false;
  const next = [...widths];
  next[leftColumn] = nextLeft;
  next[leftColumn + 1] = pair - nextLeft;
  for (const index of [leftColumn, leftColumn + 1]) {
    columns[index].dataset.width = String(next[index]);
    if (metadata[index]) {
      const literal = next[index].toLocaleString("en-US", { useGrouping: false, maximumSignificantDigits: 21 });
      columns[index].dataset.minipage = JSON.stringify({ ...metadata[index], width: `${literal}\\linewidth` });
    }
  }
  group.style.gridTemplateColumns = next.map((width) => `${width * 100}%`).join(" ");
  return true;
}

export function resizeTableBoundary(
  table: HTMLTableElement,
  leftColumn: number,
  deltaPixels: number,
) {
  const columns = Array.from(
    table.querySelectorAll<HTMLTableColElement>(":scope > colgroup > col"),
  );
  if (leftColumn < 0 || leftColumn >= columns.length - 1) return false;
  const tableWidth = table.getBoundingClientRect().width;
  if (tableWidth <= 0) return false;
  const widths = columns.map((column) => {
    const pixels = column.getBoundingClientRect().width;
    if (pixels > 0) return pixels / tableWidth;
    return /^[\d.]+%$/.test(column.style.width)
      ? Number.parseFloat(column.style.width) / 100 : NaN;
  });
  const fallback = 1 / columns.length;
  const resolved = widths.map((width) => Number.isFinite(width) && width > 0 ? width : fallback);
  const total = resolved.reduce((sum, width) => sum + width, 0);
  const ratios = resolved.map((width) => width / total);
  const left = ratios[leftColumn];
  const right = ratios[leftColumn + 1];
  const pair = left + right;
  const minimum = Math.min(0.05, pair / 2);
  const nextLeft = Math.max(minimum, Math.min(pair - minimum, left + deltaPixels / tableWidth));
  const nextRight = pair - nextLeft;
  const percentage = (ratio: number) => `${Number((ratio * 100).toFixed(6))}%`;
  columns.forEach((column, index) => { column.style.width = percentage(ratios[index]); });
  columns[leftColumn].style.width = percentage(nextLeft);
  columns[leftColumn + 1].style.width = percentage(nextRight);
  // A resize is an explicit ratio override of the source dimensions.
  table.dataset.widthMode = "manual";
  table.style.width = "100%";
  table.style.tableLayout = "fixed";
  return true;
}

export function resizeTableRow(
  table: HTMLTableElement,
  rowIndex: number,
  deltaPixels: number,
) {
  const row = table.rows.item(rowIndex);
  if (!row) return false;
  const declared = Number.parseFloat(row.dataset.height || row.style.height);
  const current = Number.isFinite(declared) && declared > 0
    ? declared
    : row.getBoundingClientRect().height;
  if (current <= 0) return false;
  const height = Math.max(20, Math.round((current + deltaPixels) * 100) / 100);
  row.dataset.height = String(height);
  row.style.height = `${height}px`;
  return true;
}

const RESIZE_HIT_SLOP = 6;

type TableBoundaryHit = {
  kind: "table";
  table: HTMLTableElement;
  boundary: number;
  cell: HTMLTableCellElement;
  axis: "column" | "row";
};

type ColumnsBoundaryHit = {
  kind: "columns";
  group: HTMLElement;
  boundary: number;
  cell: HTMLElement;
  axis: "column";
};
type BoundaryHit = TableBoundaryHit | ColumnsBoundaryHit;

function tableBoundaryAtPoint(surface: HTMLElement, target: EventTarget | null, x: number, y: number): TableBoundaryHit | null {
  const targetElement = target instanceof Element ? target : null;
  const targetTable = targetElement?.closest<HTMLTableElement>("table.rle-table");
  const tables = targetTable ? [targetTable] : Array.from(surface.querySelectorAll<HTMLTableElement>("table.rle-table"));
  for (const table of tables) {
    if (!surface.contains(table)) continue;
    const columns = table.querySelectorAll(":scope > colgroup > col").length;
    const cells = Array.from(table.querySelectorAll<HTMLTableCellElement>("td"))
      .filter((cell) => cell.closest("table") === table);
    if (columns >= 2) {
      for (const cell of cells) {
        const bounds = cell.getBoundingClientRect();
        if (y < bounds.top - RESIZE_HIT_SLOP || y > bounds.bottom + RESIZE_HIT_SLOP || Math.abs(x - bounds.right) > RESIZE_HIT_SLOP) continue;
        const grid = buildDomGrid(table);
        const col = grid.findIndex((row) => row.includes(cell)) < 0
          ? -1
          : (grid.find((row) => row.includes(cell))?.indexOf(cell) ?? -1);
        const span = Math.max(1, cell.colSpan || 1);
        const boundary = col >= 0 ? col + span - 1 : cell.cellIndex + span - 1;
        if (boundary < columns - 1)
          return { kind: "table", table, boundary, cell, axis: "column" };
      }
    }
    for (const cell of cells) {
      const bounds = cell.getBoundingClientRect();
      if (x < bounds.left - RESIZE_HIT_SLOP || x > bounds.right + RESIZE_HIT_SLOP || Math.abs(y - bounds.bottom) > RESIZE_HIT_SLOP) continue;
      const grid = buildDomGrid(table);
      const row = grid.findIndex((gridRow) => gridRow.includes(cell));
      const span = Math.max(1, cell.rowSpan || 1);
      const physicalRow = cell.parentElement as HTMLTableRowElement | null;
      const boundary = row >= 0 ? row + span - 1 : physicalRow?.rowIndex ?? -1;
      // The bottom edge of the last row is also a real row-height handle.
      if (boundary >= 0 && boundary < table.rows.length)
        return { kind: "table", table, boundary, cell, axis: "row" };
    }
  }
  return null;
}

function boundaryAtPoint(surface: HTMLElement, target: EventTarget | null, x: number, y: number): BoundaryHit | null {
  const element = target instanceof Element ? target : null;
  const nearestStructure = element?.closest<HTMLElement>(".rle-columns, table.rle-table");
  // A child structure owns its hit area, rather than an enclosing layout.
  // Thus child tables beat outer columns, and child columns can live in tables.
  if (!nearestStructure?.classList.contains("rle-columns")) {
    const table = tableBoundaryAtPoint(surface, target, x, y);
    if (table) return table;
    if (nearestStructure?.matches("table.rle-table")) return null;
  }
  const nearest = element?.closest<HTMLElement>(".rle-columns");
  const groups = nearest ? [nearest] : Array.from(surface.querySelectorAll<HTMLElement>(".rle-columns")).reverse();
  for (const group of groups) {
    if (!surface.contains(group)) continue;
    const columns = Array.from(group.querySelectorAll<HTMLElement>(":scope > .rle-column"));
    const bounds = group.getBoundingClientRect();
    if (y < bounds.top - RESIZE_HIT_SLOP || y > bounds.bottom + RESIZE_HIT_SLOP) continue;
    for (let boundary = 0; boundary < columns.length - 1; boundary += 1) {
      const left = columns[boundary].getBoundingClientRect();
      const right = columns[boundary + 1].getBoundingClientRect();
      const divider = (left.right + right.left) / 2;
      if (Math.abs(x - divider) <= RESIZE_HIT_SLOP)
        return { kind: "columns", group, boundary, cell: columns[boundary], axis: "column" };
    }
  }
  return null;
}

function resizeSnapshot(hit: BoundaryHit) {
  const elements = hit.kind === "columns"
    ? [hit.group, ...hit.group.querySelectorAll<HTMLElement>(":scope > .rle-column")]
    : [hit.table, ...hit.table.querySelectorAll<HTMLElement>(":scope > colgroup > col, :scope > tbody > tr, :scope > thead > tr, :scope > tfoot > tr")];
  const names = hit.kind === "columns" ? ["style", "data-width", "data-minipage"] : ["style", "data-width-mode", "data-height"];
  const saved = elements.map((element) => ({ element, attrs: names.map((name) => [name, element.getAttribute(name)] as const) }));
  const widths = hit.kind === "columns" ? readColumns(hit.group).widths : null;
  return {
    restore() {
      saved.forEach(({ element, attrs }) => attrs.forEach(([name, value]) => {
        if (value === null) element.removeAttribute(name); else element.setAttribute(name, value);
      }));
    },
    changed() {
      if (hit.kind === "columns" && widths) {
        const current = readColumns(hit.group).widths;
        return current.length !== widths.length || current.some((width, index) => Math.abs(width - widths[index]) > 1e-12);
      }
      return saved.some(({ element, attrs }) => attrs.some(([name, value]) => element.getAttribute(name) !== value));
    },
  };
}

function cleanHistoryHtml(surface: HTMLElement) {
  const clone = surface.cloneNode(true) as HTMLElement;
  clone.querySelectorAll("[data-rle-column-boundary], [data-rle-row-boundary]").forEach((element) => {
    element.removeAttribute("data-rle-column-boundary");
    element.removeAttribute("data-rle-row-boundary");
  });
  return clone.innerHTML;
}

/** Installs Word-like column/row-boundary hover and pointer drag behavior. */
export function observeTableColumnResize(surface: HTMLElement, onCommit: (originalHTML: string) => void) {
  let drag: (BoundaryHit & { previous: number; start: number; pointerId: number; changed: boolean; originalHTML: string; snapshot: ReturnType<typeof resizeSnapshot> }) | null = null;
  let hoveredCell: HTMLElement | null = null;
  let hoveredAxis: BoundaryHit["axis"] | null = null;
  const showBoundary = (cell: HTMLElement | null, axis: BoundaryHit["axis"] | null = null) => {
    if (hoveredCell !== cell)
      hoveredCell?.removeAttribute(`data-rle-${hoveredAxis}-boundary`);
    else if (hoveredAxis && hoveredAxis !== axis)
      hoveredCell?.removeAttribute(`data-rle-${hoveredAxis}-boundary`);
    hoveredCell = cell;
    hoveredAxis = axis;
    if (cell && axis) cell.setAttribute(`data-rle-${axis}-boundary`, "true");
    surface.toggleAttribute("data-rle-column-resize", !!cell && axis === "column");
    surface.toggleAttribute("data-rle-row-resize", !!cell && axis === "row");
  };
  const hover = (event: PointerEvent) => {
    if (drag) return;
    const hit = boundaryAtPoint(
      surface,
      event.target,
      event.clientX,
      event.clientY,
    );
    showBoundary(hit?.cell ?? null, hit?.axis ?? null);
  };
  const down = (event: PointerEvent) => {
    if (event.button !== 0 || drag) return;
    const hit = boundaryAtPoint(surface, event.target, event.clientX, event.clientY);
    if (!hit) return;
    let snapshot: ReturnType<typeof resizeSnapshot>;
    try { snapshot = resizeSnapshot(hit); }
    catch (error) {
      showBoundary(null);
      surface.dispatchEvent(new CustomEvent("rle-resize-error", { detail: error }));
      return;
    }
    event.preventDefault();
    const originalHTML = cleanHistoryHtml(surface);
    showBoundary(hit.cell, hit.axis);
    drag = {
      ...hit,
      previous: hit.axis === "column" ? event.clientX : event.clientY,
      start: hit.axis === "column" ? event.clientX : event.clientY,
      pointerId: event.pointerId,
      changed: false,
      snapshot,
      originalHTML,
    };
    try { surface.setPointerCapture?.(event.pointerId); }
    catch { cancel(); }
  };
  const move = (event: PointerEvent) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    if (!surface.contains(drag.cell)) { cancel(); return; }
    const coordinate = drag.axis === "column" ? event.clientX : event.clientY;
    const delta = coordinate - drag.previous;
    try {
      if (drag.kind === "columns") {
        readColumns(drag.group);
        drag.snapshot.restore();
      }
      const resized = drag.kind === "columns"
        ? resizeColumnsBoundary(drag.group, drag.boundary, coordinate - drag.start)
        : drag.axis === "column" ? resizeTableBoundary(drag.table, drag.boundary, delta)
          : resizeTableRow(drag.table, drag.boundary, delta);
      drag.previous = coordinate;
      if (delta && resized) drag.changed = true;
    } catch (error) {
      cancel();
      surface.dispatchEvent(new CustomEvent("rle-resize-error", { detail: error }));
    }
  };
  const up = (event: PointerEvent) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const active = drag;
    drag = null;
    showBoundary(null);
    let changed = false;
    try { changed = active.changed && surface.contains(active.cell) && active.snapshot.changed(); }
    catch { changed = false; }
    if (!changed) active.snapshot.restore();
    try { surface.releasePointerCapture?.(active.pointerId); } catch { /* Already released. */ }
    if (changed) onCommit(active.originalHTML);
  };
  const cancel = (event?: PointerEvent) => {
    if (!drag || (event && event.pointerId !== drag.pointerId)) return;
    const active = drag;
    drag = null;
    active.snapshot.restore();
    showBoundary(null);
    try { surface.releasePointerCapture?.(active.pointerId); } catch { /* Already released. */ }
  };
  const leave = () => { if (!drag) showBoundary(null); };
  surface.addEventListener("pointermove", hover);
  surface.addEventListener("pointerdown", down);
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
  window.addEventListener("pointercancel", cancel);
  surface.addEventListener("lostpointercapture", cancel);
  surface.addEventListener("pointerleave", leave);
  return () => {
    cancel();
    showBoundary(null);
    surface.removeEventListener("pointermove", hover);
    surface.removeEventListener("pointerdown", down);
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    window.removeEventListener("pointercancel", cancel);
    surface.removeEventListener("lostpointercapture", cancel);
    surface.removeEventListener("pointerleave", leave);
  };
}
