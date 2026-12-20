// Cây tài liệu dùng cho content/solution/option-content (jsonb) — kiểu và bộ
// ghi HTML/chữ trơn phải khớp đúng backend/src/engine/doctree/schema.py và
// doctree/write/html.py|text.py (một lược đồ, hai nơi triển khai).

export type Mark =
  | "bold"
  | "italic"
  | "underline"
  | "highlight"
  | "subscript"
  | "superscript";

export const FONT_SIZE_PROFILE = "examforge-article12-v1" as const;
// TableSizeA..Z represent half-point steps on the 12pt export template.
const tableSizes = Object.fromEntries(Array.from({ length: 26 }, (_, i) =>
  ["TableSize" + String.fromCharCode(65 + i), 4 + i / 2]
)) as Record<`TableSize${string}`, number>;
export const FONT_SIZE_POINTS = { ...tableSizes, tiny: 6, scriptsize: 8, footnotesize: 10, small: 11,
  normalsize: 12, large: 14.4, Large: 17.28, LARGE: 20.74, huge: 24.88, Huge: 24.88 } as const;
export type FontSizeMetadata = { name: keyof typeof FONT_SIZE_POINTS; profile: typeof FONT_SIZE_PROFILE };

export function readFontSize(value: unknown): FontSizeMetadata {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("font_size không hợp lệ");
  const record = value as Record<string, unknown>;
  if (Object.keys(record).length !== 2 || !Object.prototype.hasOwnProperty.call(record, "name")
      || !Object.prototype.hasOwnProperty.call(record, "profile") || record.profile !== FONT_SIZE_PROFILE
      || typeof record.name !== "string" || !Object.prototype.hasOwnProperty.call(FONT_SIZE_POINTS, record.name)) throw new Error("Hồ sơ cỡ chữ không được hỗ trợ");
  return { name: record.name as FontSizeMetadata["name"], profile: FONT_SIZE_PROFILE };
}
export function fontSizePoints(value: unknown): number { return FONT_SIZE_POINTS[readFontSize(value).name]; }
export type SpacingLength = { tex: string; font_size: FontSizeMetadata };
export type TableTexSpacing = {
  tabcolsep: SpacingLength;
  column_separators: Array<SpacingLength | null>;
  row_gaps: Array<SpacingLength | null>;
};
export type CellTexSpacing = { left?: SpacingLength; right?: SpacingLength };

function spacingObject(value: unknown, allowed: string[], required = allowed): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Metadata khoảng cách không hợp lệ");
  const record = value as Record<string, unknown>;
  if (Object.keys(record).some((key) => !allowed.includes(key))
      || required.some((key) => !Object.prototype.hasOwnProperty.call(record, key)))
    throw new Error("Metadata khoảng cách thiếu hoặc thừa thuộc tính");
  return record;
}
export function readSpacingLength(value: unknown, nonnegative = false): SpacingLength {
  const record = spacingObject(value, ["tex", "font_size"]);
  const match = typeof record.tex === "string"
    ? /^([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(pt|bp|cm|mm|in|em|ex|pc|dd|cc|sp)$/.exec(record.tex) : null;
  if (!match || !Number.isFinite(Number(match[1])) || (nonnegative && Number(match[1]) < 0))
    throw new Error("Độ dài khoảng cách LaTeX không hợp lệ");
  return { tex: record.tex as string, font_size: readFontSize(record.font_size) };
}
export function readTableTexSpacing(value: unknown, columns: number, rows: number): TableTexSpacing {
  const record = spacingObject(value, ["tabcolsep", "column_separators", "row_gaps"]);
  if (!Array.isArray(record.column_separators) || record.column_separators.length !== columns + 1
      || !Array.isArray(record.row_gaps) || record.row_gaps.length !== rows)
    throw new Error("Số khoảng cách không khớp cấu trúc bảng");
  return {
    tabcolsep: readSpacingLength(record.tabcolsep, true),
    column_separators: record.column_separators.map((item) => item === null ? null : readSpacingLength(item)),
    row_gaps: record.row_gaps.map((item) => item === null ? null : readSpacingLength(item)),
  };
}
export function readCellTexSpacing(value: unknown): CellTexSpacing {
  const record = spacingObject(value, ["left", "right"], []);
  if (!Object.keys(record).length) throw new Error("Khoảng cách ô bảng rỗng");
  return {
    ...("left" in record ? { left: readSpacingLength(record.left) } : {}),
    ...("right" in record ? { right: readSpacingLength(record.right) } : {}),
  };
}

export class UnsupportedSpacingError extends Error {}

/** Resolve declared lengths to CSS/Word points (1/72 inch), not TeX points. */
export function spacingLengthPoints(value: unknown): number {
  const spec = readSpacingLength(value);
  const match = /^([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*([a-z]+)$/.exec(spec.tex)!;
  const number = Number(match[1]);
  if (number === 0) return 0;
  if (match[2] === "ex") throw new UnsupportedSpacingError("Khoảng cách ex cần ngữ cảnh font đầy đủ; chưa được hỗ trợ");
  const texPoint = 72 / 72.27;
  const factors: Record<string, number> = {
    pt: texPoint, bp: 1, cm: 72 / 2.54, mm: 72 / 25.4, in: 72,
    pc: 12 * texPoint, dd: 1238 / 1157 * texPoint,
    cc: 12 * 1238 / 1157 * texPoint, sp: texPoint / 65536,
    em: fontSizePoints(spec.font_size),
  };
  const result = number * factors[match[2]];
  if (!Number.isFinite(result)) throw new Error("Khoảng cách vượt phạm vi hữu hạn");
  return result;
}

/** Positive vertical lengths are additive; negative Word spacing is not faked. */
export function verticalSpacingPoints(value: unknown): number {
  const points = spacingLengthPoints(value);
  if (points < 0) throw new UnsupportedSpacingError("Khoảng cách dọc âm chưa được hỗ trợ trong Word/PDF");
  return points;
}

export function tableRowGaps(node: TableNode): number[] {
  const spacing = node.tex_spacing === undefined ? undefined
    : readTableTexSpacing(node.tex_spacing, tableLogicalColumnCount(node.rows), node.rows.length);
  const gaps = spacing?.row_gaps.map(gap => gap === null ? 0 : verticalSpacingPoints(gap))
    ?? node.rows.map(() => 0);
  node.rows.forEach((row, y) => row.forEach(cell => {
    if (gaps.slice(y, y + (cell.rowspan || 1) - 1).some(gap => gap !== 0))
      throw new UnsupportedSpacingError("Khoảng cách sau hàng cắt qua ô rowspan chưa được hỗ trợ");
  }));
  return gaps;
}

export function tableRowPaddingStyle(gap: number | undefined): string {
  return gap ? `;padding-bottom:calc(var(--doc-cell-padding-bottom, 4px) + ${gap}pt)` : "";
}

export function hardBreakHtml(spacing?: SpacingLength, editable = false): string {
  if (spacing === undefined) return "<br>";
  const value = readSpacingLength(spacing);
  const metadata = editable ? ` data-spacing-after="${escapeHtml(JSON.stringify(value))}"` : "";
  try {
    const gap = verticalSpacingPoints(value);
    return `<br${metadata}>` + (gap ? `<span class="doc-line-gap" aria-hidden="true"${editable ? ' contenteditable="false"' : ""} style="display:block;height:${gap}pt;line-height:0"></span>` : "");
  } catch (error) {
    if (!(error instanceof UnsupportedSpacingError)) throw error;
    return `<br${metadata} title="${escapeHtml(error.message)}">`;
  }
}

/** TeX preamble @ material is owned by the preceding cell; multicolumn
 * replaces only its own left/right template, not the neighbor's padding. */
export function tableHorizontalPadding(node: TableNode): Array<Array<[number, number]>> | undefined {
  if (node.tex_spacing === undefined && !node.rows.some((row) => row.some((cell) => cell.tex_spacing !== undefined))) return undefined;
  const count = tableLogicalColumnCount(node.rows);
  const spacing = node.tex_spacing !== undefined ? readTableTexSpacing(node.tex_spacing, count, node.rows.length) : undefined;
  const sep = spacingLengthPoints(spacing?.tabcolsep ?? { tex: "6pt", font_size: { name: "normalsize", profile: FONT_SIZE_PROFILE } });
  const boundaries = spacing?.column_separators.map((item) => item === null ? null : spacingLengthPoints(item)) ?? Array<number | null>(count + 1).fill(null);
  const positions = tableCellColumns(node.rows);
  return node.rows.map((row, y) => row.map((cell, x) => {
    const col = positions[y][x], end = col + (cell.colspan || 1);
    const own = cell.tex_spacing !== undefined ? readCellTexSpacing(cell.tex_spacing) : undefined;
    const multi = (cell.colspan || 1) > 1 || cell.align !== undefined || own !== undefined;
    let left = multi ? sep : col === 0 ? boundaries[0] ?? sep : boundaries[col] !== null ? 0 : sep;
    let right = multi ? sep : boundaries[end] ?? sep;
    if (own?.left !== undefined) left = spacingLengthPoints(own.left);
    if (own?.right !== undefined) right = spacingLengthPoints(own.right);
    if (left < 0 || right < 0) throw new UnsupportedSpacingError("Khoảng đệm ngang âm chưa được hỗ trợ trong Word/PDF");
    return [left, right] as [number, number];
  }));
}

export function tableSpacingPresentation(node: TableNode): { padding?: Array<Array<[number, number]>>; rowGaps?: number[]; warning?: string } {
  let padding: Array<Array<[number, number]>> | undefined;
  try { padding = tableHorizontalPadding(node); }
  catch (error) {
    if (error instanceof UnsupportedSpacingError) return { warning: error.message };
    throw error;
  }
  try { return { padding, rowGaps: tableRowGaps(node) }; }
  catch (error) {
    if (error instanceof UnsupportedSpacingError) return { padding, warning: error.message };
    throw error;
  }
}

export function tablePaddingStyle(padding: [number, number] | undefined): string {
  return padding ? `;padding-left:${padding[0]}pt;padding-right:${padding[1]}pt` : "";
}
function sizedHtml(node: { font_size?: FontSizeMetadata }, html: string): string {
  return node.font_size !== undefined ? `<span style="font-size:${fontSizePoints(node.font_size)}pt">${html}</span>` : html;
}

export type InlineNode =
  | { type: "text"; text: string; marks?: Mark[]; color?: string; font_size?: FontSizeMetadata }
  | { type: "math"; tex: string; font_size?: FontSizeMetadata }
  | { type: "math_block"; tex: string; font_size?: FontSizeMetadata }
  | { type: "hard_break"; spacing_after?: SpacingLength }
  | { type: "image_inline"; figure_id: number | string };

export type CodeBlockNode = {
  type: "code_block";
  text: string;
  lang?: string | null;
};

export type TableCell = {
  tex_spacing?: CellTexSpacing;
  align?: "l" | "c" | "r";
  content: CellContentNode[];
  colspan?: number;
  rowspan?: number;
};
export type TableNode = {
  type: "table";
  tex_spacing?: TableTexSpacing;
  rows: TableCell[][];
  align?: string[];
  widths?: number[];
  column_widths?: Array<string | null>;
  borders?: "none" | "grid";
  row_heights?: number[];
};
export type ColumnNode = {
  width: number;
  align?: "left" | "center" | "right";
  valign?: "top" | "center" | "bottom";
  content: BlockNode[];
  minipage?: MinipageMetadata;
  table_caption?: TableCaptionRelation;
};

export type TableCaptionRelation = { version: 1; source: "captionof*" };

/** Explicit relation only; table/prose adjacency is not caption provenance. */
export function readTableCaptionRelation(value: unknown, column: ColumnNode): TableCaptionRelation {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Quan hệ bảng–chú thích không hợp lệ");
  const record = value as Record<string, unknown>;
  if (Object.keys(record).length !== 2 || record.version !== 1 || record.source !== "captionof*") {
    throw new Error("Quan hệ bảng–chú thích không được hỗ trợ");
  }
  if (!column.minipage) throw new Error("Quan hệ bảng–chú thích cần minipage nguồn");
  readMinipageMetadata(column.minipage, column.width, column.valign ?? "top");
  const blocks = column.content;
  if (blocks.length !== 2 || blocks[0].type !== "table" || blocks[1].type !== "paragraph"
      || !blocks[1].content.length || !blocks[1].content.every((node) => node.type === "text" && typeof node.text === "string")
      || !blocks[1].content.some((node) => node.type === "text" && node.text.trim())) {
    throw new Error("Quan hệ bảng–chú thích cần đúng một bảng và một đoạn chú thích chữ ở sau");
  }
  return { version: 1, source: "captionof*" };
}

export type MinipageMetadata = {
  width: string;
  position?: string;
  height?: string;
  inner_position?: string;
};

const owns = (value: object, key: string) => Object.prototype.hasOwnProperty.call(value, key);
const literalNumber = "[+-]?(?:\\d+(?:\\.\\d*)?|\\.\\d+)";
const relativeMinipageLength = new RegExp(`^(?:(${literalNumber})\\s*)?\\\\(linewidth|textwidth)$`);
const absoluteMinipageLength = new RegExp(`^(${literalNumber})\\s*(pt|bp|cm|mm|in|em|ex|pc|dd|cc|sp)$`);

function minipageDimension(raw: string, width: boolean) {
  const text = raw.trim();
  if (!width && text === "") return { relative: false, value: undefined };
  const relative = relativeMinipageLength.exec(text);
  const absolute = absoluteMinipageLength.exec(text);
  const value = relative ? Number(relative[1] || 1) : absolute ? Number(absolute[1]) : NaN;
  if (!Number.isFinite(value) || (width && value <= 0)) throw new Error("Kích thước minipage không hợp lệ");
  return { relative: !!relative, value };
}

/** Strict source metadata; missing slots and explicit empty strings are distinct. */
export function readMinipageMetadata(value: unknown, ratio?: number, valign?: string): MinipageMetadata {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("minipage phải là object");
  const record = value as Record<string, unknown>;
  const keys = ["width", "position", "height", "inner_position"];
  if (!owns(record, "width") || Object.keys(record).some((key) => !keys.includes(key))
      || Object.values(record).some((part) => typeof part !== "string")) throw new Error("Metadata minipage không hợp lệ");
  if (owns(record, "height") && !owns(record, "position")) throw new Error("minipage.height thiếu position");
  if (owns(record, "inner_position") && (!owns(record, "height") || !owns(record, "position"))) throw new Error("minipage.inner_position thiếu các slot trước");
  const metadata = { ...record } as MinipageMetadata;
  if (owns(record, "position") && !["", "t", "c", "b"].includes(metadata.position!.trim())) throw new Error("Vị trí minipage không hợp lệ");
  if (owns(record, "inner_position") && !["", "t", "c", "b", "s"].includes(metadata.inner_position!.trim())) throw new Error("Vị trí trong minipage không hợp lệ");
  const width = minipageDimension(metadata.width, true);
  if (owns(record, "height")) minipageDimension(metadata.height!, false);
  if (ratio !== undefined && width.relative && (!Number.isFinite(ratio) || Math.abs(width.value! - ratio) > 1e-9 * Math.max(1, Math.abs(ratio), Math.abs(width.value!)))) throw new Error("minipage.width không khớp tỷ lệ cột");
  const expectedValign = metadata.position?.trim() === "c" ? "center" : metadata.position?.trim() === "b" ? "bottom" : "top";
  if (valign !== undefined && valign !== expectedValign) throw new Error("minipage.position không khớp valign của cột");
  return metadata;
}

/** Bank preview keeps content readable but labels unsupported visual semantics. */
export function minipagePresentationWarning(column: ColumnNode): string | undefined {
  if (column.minipage === undefined) return undefined;
  try {
    const metadata = readMinipageMetadata(column.minipage, column.width, column.valign ?? "top");
    if (owns(metadata, "height") || owns(metadata, "inner_position")) return "Đã lưu chiều cao/căn trong minipage; bản xem trước và xuất Word chưa hỗ trợ các thuộc tính này.";
    if (owns(metadata, "position") && metadata.position!.trim() === "") return "Đã lưu position=[]; bản xem trước và xuất Word/PDF chưa hỗ trợ vị trí này.";
    if (!minipageDimension(metadata.width, true).relative) return "Chiều rộng minipage tuyệt đối chưa được giải theo ngữ cảnh.";
  } catch {
    return "Metadata minipage không hợp lệ; cần sửa trước khi xuất.";
  }
  return undefined;
}

export type ListNode = {
  type: "list";
  items: BlockNode[][];
  ordered?: boolean;
  label_format?: string;
  start?: number;
  list_kind?: "description";
  item_labels?: Array<InlineNode[] | null>;
};

export type BlockNode =
  | {
      type: "paragraph";
      content: InlineNode[];
      align?: "left" | "center" | "right" | "justify";
    }
  | { type: "math_block"; tex: string; font_size?: FontSizeMetadata }
  | TableNode
  | ListNode
  | { type: "image"; figure_id: number | string; caption?: string | null }
  | CodeBlockNode
  | { type: "columns"; columns: ColumnNode[]; align?: string; gap?: number };

// A table cell can contain ordinary inline content and nested document blocks.
export type CellContentNode = InlineNode | TableNode | CodeBlockNode
  | Extract<BlockNode, { type: "list" | "columns" | "image" }>;

/** CSS dimensions for source columns; manual ratios are deliberately separate. */
/** Logical start column of each source cell, accounting for prior row spans. */
export function tableCellColumns(rows: TableCell[][]): number[][] {
  const occupied: Array<Set<number>> = [];
  return rows.map((row, rowIndex) => {
    let column = 0;
    return row.map((cell) => {
      while (occupied[rowIndex]?.has(column)) column += 1;
      const start = column;
      const span = cell.colspan || 1;
      for (let y = rowIndex; y < rowIndex + (cell.rowspan || 1); y += 1) {
        occupied[y] ??= new Set<number>();
        for (let x = start; x < start + span; x += 1) occupied[y].add(x);
      }
      column += span;
      return start;
    });
  });
}

export function tableLogicalColumnCount(rows: TableCell[][]): number {
  const positions = tableCellColumns(rows);
  return Math.max(1, ...rows.flatMap((row, y) => row.map((cell, x) => positions[y][x] + (cell.colspan || 1))));
}

export function tableColumnPresentation(node: TableNode, count: number) {
  const source = node.column_widths?.length === count ? node.column_widths : undefined;
  const cssWidth = (dimension: string | null) => {
    if (!dimension) return "";
    const value = dimension.replace(/\s+/g, "");
    const relative = /^((?:\d+(?:\.\d*)?|\.\d+))?\\(?:linewidth|textwidth)$/.exec(value);
    // The live editor has no fixed TeX linewidth. Keep that declaration in
    // metadata and warn rather than resolving it against the table itself.
    if (relative) return "";
    const absolute = /^((?:\d+(?:\.\d*)?|\.\d+))(cm|mm|in|pt|bp)$/.exec(value);
    if (!absolute) return "";
    return absolute[2] === "bp" ? `${Number(absolute[1]) * 96 / 72}px`
      : absolute[2] === "pt" ? `${Number(absolute[1]) * 72 / 72.27}pt`
      : `${Number(absolute[1])}${absolute[2]}`;
  };
  const manual = node.widths?.length === count && node.widths.every((v) => Number.isFinite(v) && v > 0)
    ? node.widths : undefined;
  const total = manual?.reduce((a, b) => a + b, 0) || 1;
  const styles = manual ? manual.map((v) => `${v / total * 100}%`)
    : Array.from({ length: count }, () => "");
  const contentWidths = !manual && source ? source.map(cssWidth) : [];
  const warning = !manual && source?.some((v) => v && /\\(?:line|text)width/.test(v))
    ? "Đã giữ độ rộng cột tương đối; editor chưa mô phỏng linewidth/textwidth của LaTeX." : undefined;
  return { source, styles, contentWidths, warning, tableWidth: manual ? "100%" : "auto", manual: !!manual };
}

/** A declared p/m/b width belongs to the content, not the outer column. */
export function tableCellWidthPresentation(presentation: ReturnType<typeof tableColumnPresentation>, column: number, span = 1) {
  const fixed = span === 1 ? presentation.contentWidths[column] : "";
  const style = `white-space:${presentation.manual || fixed ? "normal" : "nowrap"};overflow-wrap:normal;word-break:normal`;
  return { style, wrap: (content: string) => fixed
    ? `<div class="doc-cell-fixed" style="width:${fixed};white-space:normal;overflow-wrap:normal;word-break:normal">${content}</div>` : content };
}

export type TreeDoc = {
  type: "doc";
  side?: "left" | "right" | "center";
  content: BlockNode[];
};

/** Cây rỗng — điểm khởi đầu cho một ô soạn thảo mới (câu mới, phương án mới). */
export function emptyDoc(): TreeDoc {
  return {
    type: "doc",
    content: [
      {
        type: "paragraph",
        align: "justify",
        content: [{ type: "text", text: "" }],
      },
    ],
  };
}

// `content`/`solution` có thể vẫn là chuỗi thường (đáp án `sa`, xem
// q_shortans_details.content) — không phải cây. Hai component dùng chung
// điều kiện này để rẽ nhánh.
export function isTreeDoc(value: unknown): value is TreeDoc {
  const candidate = value as { type?: unknown; content?: unknown } | null;
  return (
    !!candidate &&
    typeof candidate === "object" &&
    candidate.type === "doc" &&
    Array.isArray(candidate.content)
  );
}

export type ImageRow = {
  storage_path: string;
  url?: string;
  width?: number | null;
  img_type?: string;
};
export type ImagesById = Record<string, ImageRow>;

// Hệ quy chiếu duy nhất của q_images.width: TOÀN BỘ bề ngang tờ A4.
// Khai đủ đơn vị tại một chỗ để preview/editor dễ đối chiếu khi debug.
export const A4_REFERENCE_WIDTH_MM = 210;
export const A4_REFERENCE_WIDTH_IN = A4_REFERENCE_WIDTH_MM / 25.4;
export const A4_REFERENCE_WIDTH_PT = A4_REFERENCE_WIDTH_IN * 72;
export const A4_REFERENCE_WIDTH_PX = A4_REFERENCE_WIDTH_IN * 96;

/** Nhãn A/B/C/D của phương án đúng trong câu trắc nghiệm (mc) — dùng để
 * hiện dòng "Chọn X" ở cuối lời giải. Tự tính lúc hiển thị (không lưu vào
 * CSDL), khớp quy ước `chr(65 + idx)` đã dùng ở backend
 * (pdf_html/renderer.py, word_exporter.py, doctree/write/tex.py). */
export function mcCorrectLabel(
  options?: { is_correct?: boolean }[],
): string | null {
  const idx = (options || []).findIndex((o) => o.is_correct);
  return idx >= 0 ? String.fromCharCode(65 + idx) : null;
}

/** q_images trả về theo mảng {id, storage_path, width, img_type} — gộp
 * thành map figure_id -> row để tra nhanh lúc dựng HTML/atom ảnh. */
export function imagesById(
  images?: {
    id?: number | string;
    storage_path: string;
    url?: string;
    width?: number | null;
    img_type?: string;
  }[],
): ImagesById {
  const map: ImagesById = {};
  (images || []).forEach((img) => {
    if (img.id != null) map[String(img.id)] = img;
  });
  return map;
}

const TAG_OF: Record<Mark, string> = {
  bold: "strong",
  italic: "em",
  underline: "u",
  highlight: "mark",
  subscript: "sub",
  superscript: "sup",
};

function escapeHtml(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// Công thức TRONG DÒNG (`math`) vẫn nằm trong dòng chữ (không tách ra
// paragraph riêng như `math_block`), nhưng CỠ hiển thị dùng displaystyle
// (phân số/tổng/tích phân full cỡ như công thức khối) thay vì textstyle nén
// nhỏ mặc định của MathJax cho inline — theo yêu cầu người dùng, vì nhiều
// công thức inline trong dữ liệu thật (vd chuỗi biến đổi ở lời giải) dài và
// có phân số, nén nhỏ theo textstyle khó đọc.
export function wrapInlineMath(tex: string): string {
  return `\\(\\displaystyle ${tex}\\)`;
}
export function wrapDisplayMath(tex: string): string {
  return `\\[${tex}\\]`;
}

function defaultMathFmt(tex: string, display: boolean): string {
  return display ? wrapDisplayMath(escapeHtml(tex)) : wrapInlineMath(escapeHtml(tex));
}

/** `storage_path` lưu trong CSDL là đường dẫn thẳng vào backend (vd
 * `/static/images/...`) — phải qua tiền tố API (`NEXT_PUBLIC_API_URL`, mặc
 * định `/api`) mới load được, vì Next dev server không tự phục vụ đường dẫn
 * đó. Dùng chung cho mọi nơi dựng `<img>` từ cây (treeToHtml lẫn ảnh trôi
 * immini ở LatexRenderer.tsx). */
export function resolveImgSrc(storagePath: string): string {
  const src = (storagePath || "").replace(/\\\\/g, "/");
  // URL preview trong trình duyệt (`blob:`) và ảnh dán dạng `data:` đã là
  // URL hoàn chỉnh; không được ghép thêm tiền tố API.
  if (!src || /^(?:https?:|blob:|data:)/i.test(src)) return src;
  const apiUrl = process.env.NEXT_PUBLIC_API_URL || "/api";
  if (apiUrl.endsWith("/") && src.startsWith("/")) return apiUrl + src.slice(1);
  if (!apiUrl.endsWith("/") && !src.startsWith("/")) return apiUrl + "/" + src;
  return apiUrl + src;
}

function imgHtml(
  fid: number | string,
  images: ImagesById,
  cls: string,
): string {
  const row = images[String(fid)];
  if (!row) return `<span class="${cls} is-missing">[thiếu hình ${fid}]</span>`;
  const src = escapeHtml(resolveImgSrc(row.url || row.storage_path || ""));
  const figureAttr = ` data-figure-id="${escapeHtml(String(fid))}"`;
  if (row.width != null) {
    return `<img class="${cls}" src="${src}" alt=""${figureAttr} style="width:${(row.width * A4_REFERENCE_WIDTH_PX).toFixed(2)}px">`;
  }
  // Chưa đặt `width` (ảnh gốc) — với SVG (TikZ) hiển thị to hơn kích thước gốc
  // đọc được (x1.5) cho dễ nhìn trên WEB, theo yêu cầu người dùng (kích thước
  // gốc pdftocairo/dvisvgm dựng ra thường nhỏ hơn trông đợi). CHỈ áp dụng cho
  // khối ảnh chính (không phải ảnh nhỏ chèn trong dòng chữ), CHỈ ảnh hưởng
  // web (đọc naturalWidth SAU khi ảnh load, xem applyNativeSvgScale ở
  // LatexRenderer.tsx) — không đụng `width` lưu CSDL hay bất kỳ luồng xuất
  // PDF/Word nào (dùng hẳn code Python riêng, không qua file này).
  const scaleAttr =
    row.img_type === "tikz" && cls === "doc-figure"
      ? ` data-native-scale="1.5"`
      : "";
  return `<img class="${cls}" src="${src}" alt=""${figureAttr}${scaleAttr}>`;
}

function inlineHtml(
  nodes: CellContentNode[],
  images: ImagesById,
  mathFmt: (tex: string, display: boolean) => string,
): string {
  return (nodes || [])
    .map((n) => {
      if (n.type === "text") {
        let s = escapeHtml(n.text);
        (n.marks || []).forEach((m) => {
          const tag = TAG_OF[m];
          s = `<${tag}>${s}</${tag}>`;
        });
        if (/^#[0-9a-f]{6}$/i.test(n.color || ""))
          s = `<span style="color:${n.color}">${s}</span>`;
        return sizedHtml(n, s);
      }
      if (n.type === "math") return sizedHtml(n, mathFmt(n.tex, false));
      if (n.type === "math_block")
        return sizedHtml(n, `<span class="doc-math-block">${mathFmt(n.tex, true)}</span>`);
      if (n.type === "hard_break") {
        return hardBreakHtml(n.spacing_after);
      }
      if (n.type === "code_block") {
        const lang = escapeHtml(n.lang || "");
        return `<pre class="doc-code" data-lang="${lang}"><code>${escapeHtml(n.text)}</code></pre>`;
      }
      if (n.type === "image_inline")
        return imgHtml(n.figure_id, images, "doc-figure-inline");
      if (n.type === "table" || n.type === "list" || n.type === "columns"
        || n.type === "image")
        return blockHtml([n], images, mathFmt);
      return "";
    })
    .join("");
}

function blockHtml(
  nodes: BlockNode[],
  images: ImagesById,
  mathFmt: (tex: string, display: boolean) => string,
): string {
  return (nodes || [])
    .map((n) => {
      if (n.type === "paragraph" && n.align === "center" && n.content.length > 1 &&
          n.content.every(item => item.type === "image_inline"))
        return `<p class="doc-image-row">${inlineHtml(n.content, images, mathFmt)}</p>`;
      if (n.type === "paragraph")
        return `<p${n.align && n.align !== "left" ? ` style="text-align:${n.align}"` : ""}>${inlineHtml(n.content, images, mathFmt)}</p>`;
      if (n.type === "math_block")
        return `<p class="doc-math">${sizedHtml(n, mathFmt(n.tex, true))}</p>`;
      if (n.type === "image")
        return `<figure class="doc-figure-block">${imgHtml(n.figure_id, images, "doc-figure")}</figure>`;
      if (n.type === "table") {
        const borderMode = n.borders === "none" ? "none" : "grid";
        const cellBorder = borderMode === "none" ? "none" : "1px solid #999";
        const count = tableLogicalColumnCount(n.rows);
        const spacing = tableSpacingPresentation(n);
        const presentation = tableColumnPresentation(n, count);
        const columns = `<colgroup>${presentation.styles.map((width) => `<col${width ? ` style="width:${width}"` : ""}>`).join("")}</colgroup>`;
        const positions = tableCellColumns(n.rows);
        const rows = n.rows
          .map((row, rowIndex) => {
            const cells = row
              .map((c, cellIndex) => {
                if (c.tex_spacing !== undefined) readCellTexSpacing(c.tex_spacing);
                const colspan = c.colspan ? ` colspan="${c.colspan}"` : "";
                const rowspan = c.rowspan ? ` rowspan="${c.rowspan}"` : "";
                const column = positions[rowIndex][cellIndex];
                const alignment = c.align || n.align?.[column] || "l";
                const cssAlign = alignment === "c" ? "center" : alignment === "r" ? "right" : "left";
                const layout = tableCellWidthPresentation(presentation, column, c.colspan || 1);
                return `<td${colspan}${rowspan} style="border:${cellBorder};text-align:${cssAlign}${tablePaddingStyle(spacing.padding?.[rowIndex][cellIndex])}${tableRowPaddingStyle(spacing.rowGaps?.[rowIndex + (c.rowspan || 1) - 1])};${layout.style}">${layout.wrap(inlineHtml(c.content, images, mathFmt))}</td>`;
              })
              .join("");
            const height = n.row_heights?.[rowIndex];
            return `<tr${height ? ` style="height:${height}px"` : ""}>${cells}</tr>`;
          })
          .join("");
        const tableStyles = [`width:${presentation.tableWidth};table-layout:${presentation.manual ? "fixed" : "auto"}`, borderMode === "none" ? "border:none" : ""].filter(Boolean).join(";");
        const warning = [spacing.warning, presentation.warning].filter(Boolean).join(" ");
        return `<table class="doc-table"${warning ? ` title="${escapeHtml(warning)}"` : ""} data-borders="${borderMode}" style="${tableStyles}">${columns}${rows}</table>`;
      }
      if (n.type === "list") {
        const labeledItem = (item: BlockNode[], label: InlineNode[] | null) => {
          const prefix = label || [];
          if (item[0]?.type === "paragraph") {
            const first = { ...item[0], content: [...prefix,
              ...(prefix.length && item[0].content.length ? [{ type: "text" as const, text: " " }] : []),
              ...item[0].content] };
            return blockHtml([first, ...item.slice(1)], images, mathFmt);
          }
          return blockHtml([...(prefix.length ? [{ type: "paragraph" as const, content: prefix }] : []), ...item], images, mathFmt);
        };
        if (n.list_kind === "description") {
          return '<div class="doc-description">' + n.items.map((item, index) =>
            '<div class="doc-description-item">' + labeledItem(item, n.item_labels?.[index] ?? null) + '</div>',
          ).join("") + '</div>';
        }
        const tag = n.ordered ? "ol" : "ul";
        let counter = 0;
        const items = n.items
          .map((item, index) => {
            const label = n.item_labels?.[index];
            if (label == null) {
              counter += 1;
              return `<li>${blockHtml(item, images, mathFmt)}</li>`;
            }
            return `<li${n.ordered ? ` value="${counter}"` : ""} style="list-style-type:none">${labeledItem(item, label)}</li>`;
          })
          .join("");
        return `<${tag}>${items}</${tag}>`;
      }
      if (n.type === "columns") {
        const widths = n.columns.map((column) => `${column.width * 100}%`).join(" ");
        const gap = n.gap || 0;
        const columns = n.columns
          .map((column) => {
            const align = column.align || "left";
            const valign = column.valign === "bottom" ? "end" : column.valign === "center" ? "center" : "start";
            const warning = minipagePresentationWarning(column);
            const notice = warning ? `<p class="doc-presentation-warning" role="note">${warning}</p>` : "";
            return `<div class="doc-column"${warning ? ' data-minipage-unsupported="true"' : ""} style="text-align:${align};align-self:${valign}">${notice}${blockHtml(column.content, images, mathFmt)}</div>`;
          })
          .join("");
        return `<div class="doc-columns" style="display:grid;grid-template-columns:${widths};gap:${gap}%;break-inside:avoid;page-break-inside:avoid">${columns}</div>`;
      }
      if (n.type === "code_block") {
        const lang = escapeHtml(n.lang || "");
        return `<pre class="doc-code" data-lang="${lang}"><code>${escapeHtml(n.text)}</code></pre>`;
      }
      return "";
    })
    .join("");
}

/** Cây -> HTML, khớp doctree/write/html.py::doc_to_html. `side` left/right ->
 * đẩy ảnh lên TRƯỚC chữ để float neo đúng hàng đầu (nơi gọi tự bọc
 * `.lr-side`, xem LatexRenderer.tsx). */
export function treeToHtml(
  doc: TreeDoc,
  images: ImagesById,
  mathFmt: (tex: string, display: boolean) => string = defaultMathFmt,
): string {
  let nodes = doc.content || [];
  if (doc.side === "left" || doc.side === "right") {
    const imgs = nodes.filter((n) => n.type === "image");
    const rest = nodes.filter((n) => n.type !== "image");
    nodes = [...imgs, ...rest];
  }
  return blockHtml(nodes, images, mathFmt);
}

function inlineText(nodes: CellContentNode[]): string {
  return (nodes || [])
    .map((n) => {
      if (n.type === "text") return n.text;
      if (n.type === "math" || n.type === "math_block") return n.tex;
      if (n.type === "hard_break") return "\n";
      if (n.type === "code_block") return n.text;
      if (n.type === "table" || n.type === "list" || n.type === "columns"
        || n.type === "image") return blockText([n]);
      return "";
    })
    .join("");
}

function blockText(nodes: BlockNode[]): string {
  const out: string[] = [];
  (nodes || []).forEach((n) => {
    if (n.type === "paragraph") out.push(inlineText(n.content));
    else if (n.type === "math_block") out.push(n.tex);
    else if (n.type === "code_block") out.push(n.text);
    else if (n.type === "table") {
      n.rows.forEach((row) =>
        out.push(row.map((c) => inlineText(c.content)).join(" | ")),
      );
    } else if (n.type === "list") {
      n.items.forEach((item, index) => {
        const label = inlineText(n.item_labels?.[index] || []);
        const body = blockText(item);
        out.push(label + (label && body ? " " : "") + body);
      });
    } else if (n.type === "columns") {
      n.columns.forEach((column) => out.push(blockText(column.content)));
    }
  });
  return out.filter(Boolean).join("\n");
}

/** Cây -> chữ trơn (tóm tắt/tìm kiếm), khớp doctree/write/text.py::doc_to_text. */
export function treeToPlainText(doc: unknown): string {
  if (typeof doc === "string") return doc.trim();
  if (!isTreeDoc(doc)) return "";
  return blockText(doc.content).trim();
}
