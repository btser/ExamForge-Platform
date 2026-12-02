import {
  type TreeDoc,
  type BlockNode,
  type InlineNode,
  type TableNode,
  type ListNode,
  type CellContentNode,
  type Mark,
  type MinipageMetadata,
  emptyDoc,
  resolveImgSrc,
  wrapInlineMath,
  wrapDisplayMath,
  tableColumnPresentation,
  tableCellWidthPresentation,
  tableCellColumns,
  tableLogicalColumnCount,
  readMinipageMetadata,
  readTableCaptionRelation,
  minipagePresentationWarning,
  readFontSize,
  fontSizePoints,
  type FontSizeMetadata,
  readSpacingLength,
  readTableTexSpacing,
  readCellTexSpacing,
  hardBreakHtml,
  tableRowPaddingStyle,
  tableSpacingPresentation,
  tablePaddingStyle,
} from "@/lib/docTree";
import type { EditorImage } from "../types";
import {
  filledIconMarkup,
  isStrokeIcon,
  strokeIconPaths,
  type FilledIconName,
  type IconName,
} from "@/components/icons";


function escapeHtml(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}


function fontSizeAttributes(value: FontSizeMetadata | undefined): string {
  return value !== undefined ? ` data-font-size="${escapeHtml(JSON.stringify(readFontSize(value)))}" style="font-size:${fontSizePoints(value)}pt"` : "";
}

function fontSizeOfNode(node: Node, root: HTMLElement): FontSizeMetadata | undefined {
  let el = node.nodeType === Node.ELEMENT_NODE ? node as HTMLElement : node.parentElement;
  while (el) {
    if (el.hasAttribute("data-font-size")) {
      let raw: unknown;
      try { raw = JSON.parse(el.dataset.fontSize || ""); }
      catch { throw new Error("Metadata cỡ chữ trong editor không hợp lệ"); }
      return readFontSize(raw);
    }
    if (el === root) break;
    el = el.parentElement;
  }
  return undefined;
}

function staticIconHtml(name: IconName): string {
  const strokeIcon = isStrokeIcon(name);
  const markup = strokeIcon
    ? strokeIconPaths[name]
    : filledIconMarkup[name as FilledIconName];
  const paint = strokeIcon
    ? 'fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--icon-stroke-regular)"'
    : 'fill="currentColor"';

  return `<svg data-icon-name="${name}" aria-hidden="true" focusable="false" width="var(--icon-size-control)" height="var(--icon-size-control)" viewBox="0 0 24 24" ${paint}>${markup}</svg>`;
}

export function findImageInfo(
  figureId: string,
  images: EditorImage[],
): EditorImage | undefined {
  return images.find((i) => String(i.id) === figureId);
}

function normalizedFigureId(raw: string): number | string {
  const value = raw.trim();
  return /^\d+$/.test(value) ? Number(value) : value;
}

function parseStringArray(raw: string | undefined): string[] | undefined {
  if (!raw) return undefined;
  try {
    const value: unknown = JSON.parse(raw);
    return Array.isArray(value) && value.every((item) => typeof item === "string")
      ? value
      : undefined;
  } catch {
    return undefined;
  }
}

function listMetadataAttributes(node: ListNode): string {
  return (typeof node.label_format === "string" ? ` data-list-label-format="${escapeHtml(node.label_format)}"` : "")
    + (Number.isSafeInteger(node.start) ? ` data-list-start="${node.start}"` : "")
    + (node.list_kind === "description" ? ' data-list-kind="description"' : "")
    + (Array.isArray(node.item_labels) ? ' data-item-labels="true"' : "");
}

function renderInlineForEdit(
  nodes: CellContentNode[],
  images: EditorImage[],
  imageEditable: boolean,
  legacyImageChrome: boolean,
): string {
  return (nodes || [])
    .map((n) => {
      if (n.type === "text") {
        let html = escapeHtml(n.text) || "​";
        (n.marks || []).forEach((m) => {
          const tag =
            m === "bold"
              ? "b"
              : m === "italic"
                ? "i"
                : m === "underline"
                  ? "u"
                  : m === "subscript"
                    ? "sub"
                    : m === "superscript"
                      ? "sup"
                      : "mark";
          html = `<${tag}>${html}</${tag}>`;
        });
        if (/^#[0-9a-f]{6}$/i.test(n.color || ""))
          html = `<span style="color:${n.color}">${html}</span>`;
        return n.font_size !== undefined ? `<span${fontSizeAttributes(n.font_size)}>${html}</span>` : html;
      }
      if (n.type === "math") {
        const math = `<span class="rle-math" contenteditable="false" data-tex="${escapeHtml(n.tex)}"${fontSizeAttributes(n.font_size)}>${wrapInlineMath(escapeHtml(n.tex))}</span>​`;
        // Keep the editable caret after the formula in the same size scope.
        return n.font_size !== undefined ? `<span${fontSizeAttributes(n.font_size)}>${math}</span>` : math;
      }
      if (n.type === "math_block") {
        return `<span class="rle-mathblock rle-mathblock-cell" contenteditable="false" data-tex="${escapeHtml(n.tex)}"${fontSizeAttributes(n.font_size)}>${wrapDisplayMath(escapeHtml(n.tex))}</span>`;
      }
      if (n.type === "hard_break") return hardBreakHtml(n.spacing_after, true);
      if (n.type === "code_block")
        return `<pre class="rle-code" data-lang="${escapeHtml(n.lang || "")}">${escapeHtml(n.text)}</pre>`;
      if (n.type === "image_inline") {
        return imageInlineCardHtml(
          String(n.figure_id),
          images,
          imageEditable && legacyImageChrome,
        );
      }
      if (n.type === "table" || n.type === "list" || n.type === "columns"
        || n.type === "image")
        return renderBlockForEdit(
          n,
          images,
          imageEditable,
          "center",
          legacyImageChrome,
        );
      return "";
    })
    .join("");
}

export function imageCardHtml(
  figureId: string,
  images: EditorImage[],
  imageEditable: boolean,
  side: "left" | "right" | "center" = "center",
  caption?: string | null,
): string {
  const imgInfo = findImageInfo(figureId, images);
  const isTikz = imgInfo?.img_type === "tikz";
  const isStaged = !!imgInfo?.url?.includes("/upload/job/");
  const widthFrac = imgInfo?.width;
  const pctValue = widthFrac == null ? "" : String(Math.round(widthFrac * 100));
  const imgSrc = imgInfo
    ? resolveImgSrc(imgInfo.url || imgInfo.storage_path)
    : "";
  const missing = !!imgInfo && imgInfo.asset_exists === false;
  return `<div class="rle-image side-${side}" contenteditable="false" data-figure-id="${escapeHtml(figureId)}"${caption != null ? ` data-caption="${escapeHtml(caption)}"` : ""}${widthFrac ? ` style="--rle-image-width:${Math.min(widthFrac * 100, 100)}%"` : ""}>
    ${imageEditable ? `<div class="rle-image-head">
      ${
        imgInfo
          ? `
      <div class="rle-image-zoom">
        <button type="button" class="ui-button ui-button--secondary ui-button--small ui-button--icon rle-iz-btn" data-imgcmd="dec" title="Thu nhỏ" aria-label="Thu nhỏ ảnh">${staticIconHtml("minus")}</button>
        <input type="number" class="rle-iz-input" value="${pctValue}" placeholder="Tự động" min="1" max="100" data-imgcmd="pct" title="Cỡ ảnh theo chiều ngang vùng soạn thảo (%)">
        <span class="rle-iz-sign">%</span>
        <button type="button" class="ui-button ui-button--secondary ui-button--small ui-button--icon rle-iz-btn" data-imgcmd="inc" title="Phóng to" aria-label="Phóng to ảnh">${staticIconHtml("plus")}</button>
      </div>`
          : "<span></span>"
      }
      <div class="rle-image-actions">
        ${imageEditable && !isTikz && !isStaged ? `<button type="button" class="ui-button ui-button--secondary ui-button--small ui-button--icon" data-imgcmd="edit" title="Cắt / đổi độ phân giải" aria-label="Cắt hoặc đổi độ phân giải ảnh">${staticIconHtml("cut")}</button>` : ""}
        <button type="button" class="ui-button ui-button--danger ui-button--small ui-button--icon" data-imgcmd="del" title="Xoá ảnh" aria-label="Xoá ảnh">${staticIconHtml("trash")}</button>
      </div>
    </div>` : ""}
    ${missing ? `<div class="ui-editor-feedback ui-editor-feedback--error">Ảnh không tồn tại (${escapeHtml(figureId)})</div>` : `<img src="${escapeHtml(imgSrc)}" alt="Hình vẽ" class="rle-image-img" style="height:auto;">`}
  </div>`;
}

function imageInlineCardHtml(
  figureId: string,
  images: EditorImage[],
  imageEditable: boolean,
): string {
  const imgInfo = findImageInfo(figureId, images);
  const widthFrac = imgInfo?.width;
  const pctValue = widthFrac == null ? "" : String(Math.round(widthFrac * 100));
  const imgSrc = imgInfo
    ? resolveImgSrc(imgInfo.url || imgInfo.storage_path)
    : "";
  const missing = !!imgInfo && imgInfo.asset_exists === false;
  return `<span class="rle-imginline rle-image" contenteditable="false" data-figure-id="${escapeHtml(figureId)}">
    ${
      imageEditable && imgInfo
        ? `<span class="rle-image-zoom">
      <button type="button" class="ui-button ui-button--secondary ui-button--small ui-button--icon rle-iz-btn" data-imgcmd="dec" title="Thu nhỏ" aria-label="Thu nhỏ ảnh">${staticIconHtml("minus")}</button>
      <input type="number" class="rle-iz-input" value="${pctValue}" placeholder="Tự động" min="1" max="100" data-imgcmd="pct" title="Cỡ ảnh theo chiều ngang vùng soạn thảo (%)">
      <span class="rle-iz-sign">%</span>
      <button type="button" class="ui-button ui-button--secondary ui-button--small ui-button--icon rle-iz-btn" data-imgcmd="inc" title="Phóng to" aria-label="Phóng to ảnh">${staticIconHtml("plus")}</button>
      <button type="button" class="ui-button ui-button--danger ui-button--small ui-button--icon rle-iz-btn" data-imgcmd="del" title="Xoá ảnh" aria-label="Xoá ảnh">${staticIconHtml("trash")}</button>
    </span>`
        : ""
    }
    ${missing ? `<span class="text-danger">Ảnh không tồn tại</span>` : imgInfo ? `<img src="${escapeHtml(imgSrc)}" alt="Hình vẽ" class="rle-image-img" style="${widthFrac ? `width:${Math.min(widthFrac * 100, 100)}%;` : "width:auto;"}height:auto;">` : `<span aria-label="Hình ảnh">${staticIconHtml("image")}</span>`}
  </span>​`;
}

function renderBlockForEdit(
  node: BlockNode,
  images: EditorImage[],
  imageEditable: boolean,
  side: "left" | "right" | "center",
  legacyImageChrome: boolean,
): string {
  if (node.type === "paragraph")
    return `<p class="rle-p" style="text-align:${node.align || "justify"}">${renderInlineForEdit(node.content, images, imageEditable, legacyImageChrome)}</p>`;
  if (node.type === "math_block") {
    return `<div class="rle-mathblock" contenteditable="false" data-tex="${escapeHtml(node.tex)}"${fontSizeAttributes(node.font_size)}>${wrapDisplayMath(escapeHtml(node.tex))}</div>`;
  }
  if (node.type === "image")
    return imageCardHtml(
      String(node.figure_id),
      images,
      imageEditable && legacyImageChrome,
      side,
      node.caption,
    );
  if (node.type === "list") {
    const description = node.list_kind === "description";
    const tag = node.ordered && !description ? "ol" : "ul";
    let counter = 0;
    const items = node.items
      .map((item, index) => {
        const label = node.item_labels?.[index];
        const body = item.map((block, blockIndex) => {
          const rendered = renderBlockForEdit(block, images, imageEditable, side, legacyImageChrome);
          return label?.length && blockIndex === 0 && block.type === "paragraph"
            ? rendered.replace('style="', 'style="display:inline;') : rendered;
        }).join("");
        if (!description && label == null) {
          counter += 1;
          return `<li>${body}</li>`;
        }
        const labelHtml = label != null
          ? `<span class="rle-item-label" data-rle-item-label="true" contenteditable="true">${renderInlineForEdit(label, images, imageEditable, legacyImageChrome) || "​"}</span>` : "";
        const separator = label?.length && item.length
          ? '<span data-rle-label-separator="true" contenteditable="false" aria-hidden="true"> </span>' : "";
        const value = !description && node.ordered ? ` value="${counter}"` : "";
        return `<li${value} style="list-style-type:none">${labelHtml}${separator}<div data-rle-item-body="true" style="display:inline">${body}</div></li>`;
      })
      .join("");
    return `<${tag} class="rle-list"${listMetadataAttributes(node)}${description ? ' style="list-style-type:none;margin:0;padding:0"' : ""}>${items}</${tag}>`;
  }
  if (node.type === "table") {
    const borderMode = node.borders === "none" ? "none" : "grid";
    const cellBorder = borderMode === "none" ? "none" : "1px solid #999";
    const columnCount = node.widths?.length || tableLogicalColumnCount(node.rows);
    const presentation = tableColumnPresentation(node, columnCount);
    const texSpacing = node.tex_spacing !== undefined
      ? readTableTexSpacing(node.tex_spacing, columnCount, node.rows.length) : undefined;
    const spacingPresentation = tableSpacingPresentation(node);
    const columns = `<colgroup>${presentation.styles
      .map((width) => `<col${width ? ` style="width:${width}"` : ""}>`)
      .join("")}</colgroup>`;
    const positions = tableCellColumns(node.rows);
    const rows = node.rows
      .map(
        (row, rowIndex) => {
          const cells = row.map((c, cellIndex) => {
            const alignment = c.align || node.align?.[positions[rowIndex][cellIndex]];
            const textAlign = alignment === "c"
              ? "center"
              : alignment === "r" ? "right" : "left";
            const spacing = c.tex_spacing !== undefined ? ` data-tex-cell-spacing="${escapeHtml(JSON.stringify(readCellTexSpacing(c.tex_spacing)))}"` : "";
            const layout = tableCellWidthPresentation(presentation, positions[rowIndex][cellIndex], c.colspan || 1);
            return `<td${spacing}${c.align ? ` data-cell-align="${c.align}"` : ""}${c.colspan && c.colspan > 1 ? ` colspan="${c.colspan}"` : ""}${c.rowspan && c.rowspan > 1 ? ` rowspan="${c.rowspan}"` : ""} style="border:${cellBorder}${alignment ? `;text-align:${textAlign}` : ""}${tablePaddingStyle(spacingPresentation.padding?.[rowIndex][cellIndex])}${tableRowPaddingStyle(spacingPresentation.rowGaps?.[rowIndex + (c.rowspan || 1) - 1])};${layout.style}">${layout.wrap(renderInlineForEdit(c.content, images, imageEditable, legacyImageChrome))}</td>`;
          }).join("");
          return `<tr${node.row_heights?.[rowIndex] ? ` data-height="${node.row_heights[rowIndex]}" style="height:${node.row_heights[rowIndex]}px"` : ""}>${cells}</tr>`;
        },
      )
      .join("");
    const tableStyles = [`width:${presentation.tableWidth};table-layout:${presentation.manual ? "fixed" : "auto"}`, borderMode === "none" ? "border:none" : ""].filter(Boolean).join(";");
    const warning = [spacingPresentation.warning, presentation.warning].filter(Boolean).join(" ");
    const spacing = (texSpacing ? ` data-tex-spacing="${escapeHtml(JSON.stringify(texSpacing))}"` : "")
      + (warning ? ` title="${escapeHtml(warning)}"` : "");
    return `<table class="rle-table"${spacing} data-borders="${borderMode}" data-width-mode="${presentation.manual ? "manual" : "auto"}" data-initial-column-styles="${escapeHtml(JSON.stringify(presentation.styles))}"${presentation.source ? ` data-source-column-widths="${escapeHtml(JSON.stringify(presentation.source))}"` : ""}${tableStyles ? ` style="${tableStyles}"` : ""}${node.align ? ` data-align="${escapeHtml(JSON.stringify(node.align))}"` : ""}>${columns}<tbody>${rows}</tbody></table>`;
  }
  if (node.type === "columns") {
    const widths = node.columns
      .map((column) => `${column.width * 100}%`)
      .join(" ");
    const columns = node.columns
      .map((column) => {
        const metadata = column.minipage !== undefined ? readMinipageMetadata(column.minipage, column.width, column.valign ?? "top") : undefined;
        const source = metadata ? ` data-minipage="${escapeHtml(JSON.stringify(metadata))}"` : "";
        const tableCaption = column.table_caption !== undefined
          ? ` data-table-caption="${escapeHtml(JSON.stringify(readTableCaptionRelation(column.table_caption, column)))}"` : "";
        const warning = minipagePresentationWarning(column);
        const body = column.content
          .map((block) =>
            renderBlockForEdit(block, images, imageEditable, "center", legacyImageChrome),
          )
          .join("");
        return `<div class="rle-column" data-width="${column.width}"${source}${tableCaption} data-align="${column.align || "left"}" data-valign="${column.valign || "top"}"${warning ? ` title="${escapeHtml(warning)}" aria-description="${escapeHtml(warning)}"` : ""} style="text-align:${column.align || "left"}">${body}</div>`;
      })
      .join("");
    return `<div class="rle-columns" data-gap="${node.gap || 0}"${node.align ? ` data-align="${escapeHtml(node.align)}"` : ""} style="display:grid;grid-template-columns:${widths}">${columns}</div>`;
  }
  if (node.type === "code_block") {
    return `<pre class="rle-code" data-lang="${escapeHtml(node.lang || "")}">${escapeHtml(node.text)}</pre>`;
  }
  return "";
}

export function renderDocForEdit(
  doc: TreeDoc,
  images: EditorImage[],
  imageEditable: boolean,
  legacyImageChrome = true,
): string {
  const content = doc.content?.length ? doc.content : emptyDoc().content;
  const side: "left" | "right" | "center" = doc.side ?? "center";
  if (side === "right") {
    const imageBlocks = content.filter((block) => block.type === "image");
    if (imageBlocks.length) {
      const floatedImages = imageBlocks
        .map((block) => renderBlockForEdit(block, images, imageEditable, side, legacyImageChrome))
        .join("");
      const anchoredContent = content
        .map((block) =>
          block.type === "image"
            ? `<span class="rle-image-anchor" contenteditable="false" data-figure-id="${escapeHtml(String(block.figure_id))}"${block.caption != null ? ` data-caption="${escapeHtml(block.caption)}"` : ""} hidden></span>`
            : renderBlockForEdit(block, images, imageEditable, side, legacyImageChrome),
        )
        .join("");
      return floatedImages + anchoredContent;
    }
  }
  return content
    .map((b) => renderBlockForEdit(b, images, imageEditable, side, legacyImageChrome))
    .join("");
}


function marksOfNode(node: Node, root: HTMLElement): Mark[] {
  const marks: Mark[] = [];
  const resolved = {
    bold: false,
    italic: false,
    underline: false,
    highlight: false,
  };
  let el: HTMLElement | null = node.parentElement;
  while (el && el !== root) {
    const tag = el.tagName;
    const style = el.getAttribute("style") || "";
    // execCommand commonly represents "toggle off" with a CSS reset nested
    // inside the original semantic tag. Resolve each mark from the nearest
    // declaration outwards so an outer <b>/<i>/<u> cannot re-enable it.
    if (!resolved.bold) {
      if (/font-weight\s*:\s*(normal|[1-5]00)/i.test(style))
        resolved.bold = true;
      else if (
        tag === "B" ||
        tag === "STRONG" ||
        /font-weight\s*:\s*(bold|[6-9]00)/i.test(style)
      ) {
        marks.push("bold");
        resolved.bold = true;
      }
    }
    if (!resolved.italic) {
      if (/font-style\s*:\s*normal/i.test(style)) resolved.italic = true;
      else if (
        tag === "I" ||
        tag === "EM" ||
        /font-style\s*:\s*italic/i.test(style)
      ) {
        marks.push("italic");
        resolved.italic = true;
      }
    }
    if (!resolved.underline) {
      if (
        /text-decoration(?:-line)?\s*:[^;]*(?:none|no-underline)/i.test(style)
      )
        resolved.underline = true;
      else if (
        tag === "U" ||
        /text-decoration(?:-line)?\s*:[^;]*underline/i.test(style)
      ) {
        marks.push("underline");
        resolved.underline = true;
      }
    }
    if (tag === "SUB") marks.push("subscript");
    if (tag === "SUP") marks.push("superscript");
    if (!resolved.highlight) {
      if (
        el.dataset.rleHighlightReset === "true" ||
        /background(-color)?\s*:[^;]*(?:transparent|rgba?\(0,\s*0,\s*0,\s*0\))/i.test(style)
      )
        resolved.highlight = true;
      else if (
        tag === "MARK" ||
        /background(-color)?\s*:/i.test(style)
      ) {
        marks.push("highlight");
        resolved.highlight = true;
      }
    }
    el = el.parentElement;
  }
  return [...new Set(marks)];
}

export function normalizeTextColor(value: string): string | undefined {
  const color = value.trim().toLowerCase();
  const longHex = /^#([0-9a-f]{6})$/.exec(color);
  if (longHex) return `#${longHex[1]}`;
  const shortHex = /^#([0-9a-f]{3})$/.exec(color);
  if (shortHex)
    return `#${shortHex[1]
      .split("")
      .map((digit) => digit + digit)
      .join("")}`;
  const rgb =
    /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([\d.]+))?\s*\)$/.exec(
      color,
    );
  if (!rgb || (rgb[4] != null && Number(rgb[4]) === 0)) return undefined;
  const channel = (part: string) =>
    Math.max(0, Math.min(255, Number(part)))
      .toString(16)
      .padStart(2, "0");
  return `#${channel(rgb[1])}${channel(rgb[2])}${channel(rgb[3])}`;
}

export function textColorOfNode(node: Node, root: HTMLElement): string | undefined {
  let el: HTMLElement | null =
    node.nodeType === Node.ELEMENT_NODE
      ? (node as HTMLElement)
      : node.parentElement;
  while (el && el !== root) {
    const color = normalizeTextColor(el.style.color || "");
    if (color) return color;
    el = el.parentElement;
  }
  return undefined;
}

function reconcileTable(table: HTMLTableElement): TableNode {
  const rows = Array.from(
    table.querySelectorAll(":scope > tbody > tr"),
  ).map((tr) =>
    Array.from(tr.children).map((td) => {
      const cell = td as HTMLTableCellElement;
      return {
        content: reconcileInline(cell, true),
        ...(cell.hasAttribute("data-tex-cell-spacing")
          ? { tex_spacing: readCellTexSpacing(JSON.parse(cell.dataset.texCellSpacing || "null")) } : {}),
        ...(cell.dataset.cellAlign === "l" || cell.dataset.cellAlign === "c" || cell.dataset.cellAlign === "r"
          ? { align: (cell.style.textAlign === "center" ? "c" : cell.style.textAlign === "right" ? "r" : cell.style.textAlign === "left" ? "l" : cell.dataset.cellAlign) as "l" | "c" | "r" } : {}),
        ...(cell.colSpan > 1 ? { colspan: cell.colSpan } : {}),
        ...(cell.rowSpan > 1 ? { rowspan: cell.rowSpan } : {}),
      };
    }),
  );
  const columns = Array.from(
    table.querySelectorAll(":scope > colgroup > col"),
  );
  const styles = columns.map((column) => (column as HTMLTableColElement).style.width);
  let source: Array<string | null> | undefined;
  let initialStyles: string[] | undefined;
  try {
    const value: unknown = JSON.parse(table.dataset.sourceColumnWidths || "null");
    if (Array.isArray(value) && value.length === columns.length
      && value.every((v) => v === null || typeof v === "string")) source = value;
    initialStyles = parseStringArray(table.dataset.initialColumnStyles);
  } catch { /* Legacy tables have no source width metadata. */ }
  const sameStyle = (left: string, right: string) => {
    if (left === right) return true;
    const a = /^([\d.]+)(%|cm|mm|in|pt|px)$/.exec(left);
    const b = /^([\d.]+)(%|cm|mm|in|pt|px)$/.exec(right);
    return !!a && !!b && a[2] === b[2] && Math.abs(Number(a[1]) - Number(b[1])) < 0.0001;
  };
  const manual = table.dataset.widthMode !== "auto"
    || (initialStyles !== undefined && (styles.length !== initialStyles.length
      || styles.some((style, i) => !sameStyle(style, initialStyles![i]))));
  const tablePixels = table.getBoundingClientRect().width;
  const rawWidths = styles.map((style, i) => {
    if (/^[\d.]+%$/.test(style)) return Number.parseFloat(style) / 100;
    const pixels = columns[i].getBoundingClientRect().width;
    return tablePixels > 0 && pixels > 0 ? pixels / tablePixels : NaN;
  });
  const totalWidth = rawWidths.reduce((total, width) => total + width, 0);
  const rowHeights = Array.from(table.rows).map((row) =>
    Number(row.dataset.height || 0)
  );
  const domGrid: Array<Array<HTMLTableCellElement | undefined>> = [];
  Array.from(table.rows).forEach((row, rowIndex) => {
    domGrid[rowIndex] ??= [];
    let column = 0;
    Array.from(row.cells).forEach((cell) => {
      while (domGrid[rowIndex][column]) column += 1;
      for (let y = rowIndex; y < rowIndex + cell.rowSpan; y += 1) {
        domGrid[y] ??= [];
        for (let x = column; x < column + cell.colSpan; x += 1)
          domGrid[y][x] = cell;
      }
      column += cell.colSpan;
    });
  });
  const storedAlign = parseStringArray(table.dataset.align);
  const derivedAlign = Array.from(
    { length: Math.max(0, ...domGrid.map((row) => row.length)) },
    (_, column) => {
      const value = domGrid.map((row) => row[column])
        .find((cell) => cell?.colSpan === 1 && !cell.dataset.cellAlign && !!cell.style.textAlign)?.style.textAlign;
      return value === "center" ? "c" : value === "right" ? "r" : value === "left" ? "l" : storedAlign?.[column] || "l";
    },
  );
  const hasCellAlignment = domGrid.some((row) =>
    row.some((cell) => !!cell?.style.textAlign)
  );
  const tableAlign = hasCellAlignment ? derivedAlign : storedAlign;
  return {
    type: "table",
    rows,
    ...(table.hasAttribute("data-tex-spacing")
      ? { tex_spacing: readTableTexSpacing(JSON.parse(table.dataset.texSpacing || "null"),
          Math.max(0, ...domGrid.map((row) => row.length)), rows.length) } : {}),
    ...(tableAlign ? { align: tableAlign } : {}),
    ...(source ? { column_widths: source } : {}),
    ...(table.dataset.borders === "none" || table.dataset.borders === "grid"
      ? { borders: table.dataset.borders as "none" | "grid" } : {}),
    ...(manual && rawWidths.length && rawWidths.every((width) => Number.isFinite(width) && width > 0) && totalWidth > 0
      ? { widths: rawWidths.map((width) => width / totalWidth) }
      : {}),
    ...(rowHeights.some(Boolean)
      ? { row_heights: rowHeights.map((height) => height || 32) }
      : {}),
  };
}

function reconcileInline(container: HTMLElement): InlineNode[];
function reconcileInline(
  container: HTMLElement,
  allowNestedTables: true,
): CellContentNode[];
function reconcileInline(
  container: HTMLElement,
  allowNestedTables = false,
): CellContentNode[] {
  const out: CellContentNode[] = [];
  function walk(node: ChildNode) {
    if (node.nodeType === Node.TEXT_NODE) {
      const text = (node.textContent || "").replace(/​/g, "");
      if (text.length) {
        const marks = marksOfNode(node, container);
        const color = textColorOfNode(node, container);
        const fontSize = fontSizeOfNode(node, container);
        out.push({
          type: "text",
          text,
          ...(marks.length ? { marks } : {}),
          ...(color ? { color } : {}),
          ...(fontSize ? { font_size: fontSize } : {}),
        });
      }
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    const el = node as HTMLElement;
    if (el.tagName === "TABLE" && allowNestedTables) {
      out.push(reconcileTable(el as HTMLTableElement));
      return;
    }
    if (allowNestedTables && el.matches(
      "ol, ul, .rle-columns, .rle-image-anchor, .rle-image",
    )) {
      for (const block of reconcileBlocks(container, [el])) {
        if (block.type === "paragraph") out.push(...block.content);
        else out.push(block);
      }
      return;
    }
    if (el.classList.contains("rle-math")) {
      const fontSize = fontSizeOfNode(el, container);
      out.push({ type: "math", tex: el.dataset.tex || "", ...(fontSize ? { font_size: fontSize } : {}) });
      return;
    }
    if (el.classList.contains("rle-mathblock")) {
      const fontSize = fontSizeOfNode(el, container);
      out.push({ type: "math_block", tex: el.dataset.tex || "", ...(fontSize ? { font_size: fontSize } : {}) });
      return;
    }
    if (el.classList.contains("rle-imginline")) {
      out.push({
        type: "image_inline",
        figure_id: normalizedFigureId(el.dataset.figureId || ""),
      });
      return;
    }
    if (el.classList.contains("rle-code") && allowNestedTables) {
      out.push({
        type: "code_block",
        text: el.textContent || "",
        ...(el.dataset.lang ? { lang: el.dataset.lang } : {}),
      });
      return;
    }
    if (el.tagName === "BR") {
      out.push({ type: "hard_break", ...(el.hasAttribute("data-spacing-after")
        ? { spacing_after: readSpacingLength(JSON.parse(el.dataset.spacingAfter || "null")) } : {}) });
      return;
    }
    el.childNodes.forEach(walk);
  }
  container.childNodes.forEach(walk);
  const merged: CellContentNode[] = [];
  out.forEach((n) => {
    const prev = merged[merged.length - 1];
    if (
      prev &&
      prev.type === "text" &&
      n.type === "text" &&
      JSON.stringify(prev.marks || []) === JSON.stringify(n.marks || []) &&
      prev.color === n.color && JSON.stringify(prev.font_size) === JSON.stringify(n.font_size)
    ) {
      prev.text += n.text;
    } else merged.push(n);
  });
  return merged.length ? merged : [{ type: "text", text: "" }];
}


function ownedLabel(item: HTMLElement): HTMLElement | undefined {
  return Array.from(item.querySelectorAll<HTMLElement>('[data-rle-item-label="true"]'))
    .find((node) => node.closest("li") === item);
}

function normalizeListBody(body: HTMLElement) {
  // Enter/paste may wrap a table/list/paragraph in an unknown DIV. Unwrap that
  // shell first so normalizing it as inline text cannot flatten nested blocks.
  for (const child of Array.from(body.children) as HTMLElement[]) {
    if (!child.matches("p.rle-p, .rle-mathblock, .rle-image, .rle-image-anchor, .rle-columns, ol, ul, table, pre")
      && child.querySelector("p, ol, ul, table, pre, .rle-columns, .rle-mathblock, .rle-image")) {
      child.replaceWith(...Array.from(child.childNodes));
      normalizeListBody(body);
      return;
    }
  }
  normalizeEditableBlocks(body);
}

function reconcileLabeledItem(item: HTMLElement): { blocks: BlockNode[]; label: InlineNode[] | null } {
  const labelElement = ownedLabel(item);
  let label: InlineNode[] | null = null;
  if (labelElement) {
    const labelHost = document.createElement("span");
    labelHost.append(labelElement.cloneNode(true));
    label = reconcileInline(labelHost).filter((node) => node.type !== "text" || node.text !== "");
  }
  const body = item.cloneNode(true) as HTMLElement;
  ownedLabel(body)?.remove();
  Array.from(body.querySelectorAll<HTMLElement>('[data-rle-label-separator="true"]'))
    .filter((node) => node.closest("li") === body).forEach((node) => node.remove());
  Array.from(body.querySelectorAll<HTMLElement>('[data-rle-item-body="true"]'))
    .filter((node) => node.closest("li") === body)
    .forEach((node) => node.replaceWith(...Array.from(node.childNodes)));
  normalizeListBody(body);
  return { blocks: reconcileBlocks(body), label };
}

function readListMetadata(element: HTMLElement): Partial<ListNode> {
  const metadata: Partial<ListNode> = {};
  if (element.hasAttribute("data-list-label-format")) metadata.label_format = element.dataset.listLabelFormat || "";
  const start = element.dataset.listStart?.trim();
  if (start && /^[+-]?\d+$/.test(start) && Number.isSafeInteger(Number(start))) metadata.start = Number(start);
  if (element.dataset.listKind === "description") metadata.list_kind = "description";
  return metadata;
}

function reconcileBlocks(surface: HTMLElement, elements?: HTMLElement[]): BlockNode[] {
  const blocks: BlockNode[] = [];
  const anchoredImageIds = new Set(
    Array.from(
      surface.querySelectorAll<HTMLElement>(":scope > .rle-image-anchor"),
    ).map((anchor) => anchor.dataset.figureId || ""),
  );
  (elements || Array.from(surface.querySelectorAll<HTMLElement>(":scope > *"))).forEach((elRaw) => {
    const el = elRaw as HTMLElement;
    if (el.classList.contains("rle-p")) {
      const align = (el.style.textAlign || getComputedStyle(el).textAlign) as
        | "left"
        | "center"
        | "right"
        | "justify"
        | "";
      blocks.push({
        type: "paragraph",
        content: reconcileInline(el),
        ...(align && align !== "left" ? { align } : {}),
      });
    } else if (el.classList.contains("rle-mathblock")) {
      const fontSize = fontSizeOfNode(el, surface);
      blocks.push({ type: "math_block", tex: el.dataset.tex || "", ...(fontSize ? { font_size: fontSize } : {}) });
    } else if (el.classList.contains("rle-image-anchor")) {
      blocks.push({
        type: "image",
        figure_id: normalizedFigureId(el.dataset.figureId || ""),
        ...(el.dataset.caption != null ? { caption: el.dataset.caption } : {}),
      });
    } else if (
      el.classList.contains("rle-image") &&
      !anchoredImageIds.has(el.dataset.figureId || "")
    ) {
      blocks.push({
        type: "image",
        figure_id: normalizedFigureId(el.dataset.figureId || ""),
        ...(el.dataset.caption != null ? { caption: el.dataset.caption } : {}),
      });
    } else if (el.tagName === "OL" || el.tagName === "UL") {
      const metadata = readListMetadata(el);
      const children = Array.from(el.children).filter((node) => node.tagName === "LI") as HTMLElement[];
      const hasLabels = el.dataset.itemLabels === "true" || metadata.list_kind === "description"
        || children.some((item) => !!ownedLabel(item));
      const enhanced = hasLabels || metadata.label_format !== undefined || metadata.start !== undefined;
      if (enhanced) {
        const values = children.map(reconcileLabeledItem);
        blocks.push({ type: "list", ordered: metadata.list_kind === "description" ? false : el.tagName === "OL",
          items: values.map((value) => value.blocks), ...metadata,
          ...(hasLabels ? { item_labels: values.map((value) => value.label) } : {}) });
        return;
      }
      const items = children.map((li) => {
        const nestedBlocks = reconcileBlocks(li as HTMLElement);
        if (nestedBlocks.length) return nestedBlocks;
        return [
          {
            type: "paragraph" as const,
            content: reconcileInline(li as HTMLElement),
            ...((li as HTMLElement).style.textAlign &&
            (li as HTMLElement).style.textAlign !== "left"
              ? {
                  align: (li as HTMLElement).style.textAlign as
                    | "center"
                    | "right"
                    | "justify",
                }
              : {}),
          },
        ];
      });
      blocks.push({ type: "list", ordered: el.tagName === "OL", items });
    } else if (el.tagName === "TABLE") {
      blocks.push(reconcileTable(el as HTMLTableElement));
    } else if (el.classList.contains("rle-columns")) {
      const columns = Array.from(
        el.querySelectorAll<HTMLElement>(":scope > .rle-column"),
      ).map((column) => {
        const width = Number(column.dataset.width);
        if (!Number.isFinite(width) || width <= 0) throw new Error("Tỷ lệ cột không hợp lệ");
        let minipage: MinipageMetadata | undefined;
        if (column.hasAttribute("data-minipage")) {
          let raw: unknown;
          try { raw = JSON.parse(column.dataset.minipage || ""); }
          catch { throw new Error("Metadata minipage trong editor không hợp lệ"); }
          minipage = readMinipageMetadata(raw, width, column.dataset.valign || "top");
        }
        const result = {
          width,
          align: (column.dataset.align || "left") as "left" | "center" | "right",
          valign: (column.dataset.valign || "top") as "top" | "center" | "bottom",
          content: reconcileBlocks(column),
          ...(minipage ? { minipage } : {}),
        };
        if (column.hasAttribute("data-table-caption")) {
          let raw: unknown;
          try { raw = JSON.parse(column.dataset.tableCaption || ""); }
          catch { throw new Error("Quan hệ bảng–chú thích trong editor không hợp lệ"); }
          return { ...result, table_caption: readTableCaptionRelation(raw, result) };
        }
        return result;
      });
      blocks.push({
        type: "columns",
        columns,
        ...(el.dataset.align ? { align: el.dataset.align } : {}),
        gap: Number(el.dataset.gap || 0),
      });
    } else if (el.tagName === "PRE") {
      blocks.push({
        type: "code_block",
        text: el.textContent || "",
        lang: el.dataset.lang || "",
      });
    }
  });
  return blocks;
}

/**
 * contenteditable không đảm bảo dùng cùng một tag giữa các trình duyệt:
 * Enter/paste có thể sinh DIV, SPAN, BR hoặc text node trực tiếp ở cấp surface.
 * Chuẩn hóa chúng về paragraph trước khi đọc TreeDoc để nội dung không bị bỏ qua.
 */
export function normalizeEditableBlocks(surface: HTMLElement) {
  const isKnownTopLevel = (element: HTMLElement) =>
    element.matches(
      "p.rle-p, .rle-mathblock, .rle-image, .rle-image-anchor, .rle-columns, ol, ul, table, pre",
    );

  Array.from(surface.childNodes).forEach((node) => {
    if (node.nodeType === Node.TEXT_NODE) {
      if (!(node.textContent || "").replace(/\u200b/g, "").length) {
        node.remove();
        return;
      }
      const paragraph = document.createElement("p");
      paragraph.className = "rle-p";
      paragraph.style.textAlign = "justify";
      node.replaceWith(paragraph);
      paragraph.append(node);
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    const element = node as HTMLElement;
    if (isKnownTopLevel(element)) return;

    const paragraph = document.createElement("p");
    paragraph.className = "rle-p";
    paragraph.style.textAlign = element.style.textAlign || "justify";
    if (element.hasAttribute("data-font-size")) {
      const value = fontSizeOfNode(element, element)!;
      paragraph.dataset.fontSize = JSON.stringify(value);
      paragraph.style.fontSize = `${fontSizePoints(value)}pt`;
    }
    if (element.tagName === "BR") {
      element.replaceWith(paragraph);
      paragraph.append(element);
    } else {
      while (element.firstChild) paragraph.append(element.firstChild);
      element.replaceWith(paragraph);
    }
  });
}

export function reconcileDoc(
  surface: HTMLElement,
  side: "left" | "right" | "center",
): TreeDoc {
  normalizeEditableBlocks(surface);
  const blocks = reconcileBlocks(surface);
  const doc: TreeDoc = {
    type: "doc",
    content: blocks.length ? blocks : emptyDoc().content,
  };
  // schema.py từ chối side:"center" ghi tường minh (đó là mặc định) — chỉ
  // gắn `side` khi thật sự trôi phải.
  if (side !== "center") doc.side = side;
  return doc;
}
