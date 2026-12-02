"""Lược đồ cây tài liệu + bộ kiểm tra hợp lệ.

Đây là bản chốt của mục 3 trong docs/chuan-hoa-du-lieu.md, viết thành mã để
kiểm được tự động. `validate(doc)` trả về danh sách lỗi; rỗng nghĩa là hợp lệ.
"""
import re
import math
from .presentation import validate_column_minipage, PresentationSyntaxError
from .font_sizes import font_size_points
from .spacing import validate_length, validate_cell_spacing, validate_table_spacing
from .table_captions import validate_table_caption

# Source dimensions are retained separately from user-edited width ratios.
TEX_DIMENSION_RE = re.compile(
    r"(?:(?P<absolute>(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*(?P<unit>cm|mm|in|pt|bp)"
    r"|(?P<relative>(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))?\s*\\(?P<reference>linewidth|textwidth))"
)


def valid_tex_dimension(value):
    if not isinstance(value, str):
        return False
    match = TEX_DIMENSION_RE.fullmatch(value.strip())
    if not match:
        return False
    number = float(match.group("absolute") or match.group("relative") or 1)
    return math.isfinite(number) and number > 0


SIDES = {"left", "right", "center"}
MARKS = {"bold", "italic", "underline", "highlight", "subscript", "superscript"}

# type -> (trường bắt buộc, trường được phép thêm)
BLOCK = {
    "paragraph":  ({"content"}, {"align"}),
    "math_block": ({"tex"}, {"font_size"}),
    "table":      ({"rows"}, {"align", "widths", "column_widths", "row_heights", "borders", "tex_spacing"}),
    # Source metadata only; current writers still use their existing markers.
    "list":       ({"items"}, {"ordered", "label_format", "start", "list_kind", "item_labels"}),
    "image":      ({"figure_id"}, {"caption"}),
    "code_block": ({"text"}, {"lang"}),
    "columns":    ({"columns"}, {"align", "gap"}),
}
INLINE = {
    "text":         ({"text"}, {"marks", "color", "font_size"}),
    "math":         ({"tex"}, {"font_size"}),
    "math_block":   ({"tex"}, {"font_size"}),
    "hard_break":   (set(), {"spacing_after"}),
    "image_inline": ({"figure_id"}, set()),
}

# Ngắt dòng phải nằm ở cấu trúc, không được lẫn vào chuỗi — bất biến 2, mục 12.
FORBIDDEN_IN_TEXT = re.compile(r"\n|\\\\|\\newline|<br\s*/?>", re.I)
STRUCTURAL_TEX_IN_TEXT = re.compile(
    r"\\(?:begin|end)\{(?:itemize|enumerate|description|tabular|minipage)\}|\\item\b"
)


def validate(doc, figure_ids=None):
    """doc -> danh sách lỗi dạng chuỗi. figure_ids: các id có thật trong q_images."""
    errs = []

    def err(path, msg):
        errs.append(f"{path}: {msg}")

    def check_inline(nodes, path):
        if not isinstance(nodes, list):
            return err(path, "content phải là mảng")
        for i, n in enumerate(nodes):
            p = f"{path}[{i}]"
            t = n.get("type")
            if t not in INLINE:
                err(p, f"loại nút chữ không hợp lệ: {t!r}")
                continue
            need, opt = INLINE[t]
            check_keys(n, need, opt, p)
            if t == "hard_break" and "spacing_after" in n:
                try:
                    validate_length(n["spacing_after"])
                except ValueError as exc:
                    err(p + ".spacing_after", str(exc))
            if "font_size" in n:
                try:
                    font_size_points(n["font_size"])
                except ValueError as exc:
                    err(p + ".font_size", str(exc))
            if t == "text":
                if FORBIDDEN_IN_TEXT.search(n.get("text", "")):
                    err(p, "nút text chứa ký hiệu ngắt dòng — phải dùng hard_break")
                if STRUCTURAL_TEX_IN_TEXT.search(n.get("text", "")):
                    err(p, "nút text chứa lệnh cấu trúc LaTeX — phải là node list/table/columns")
                for m in n.get("marks", []):
                    if m not in MARKS:
                        err(p, f"dấu định dạng lạ: {m!r}")
                marks = set(n.get("marks", []))
                if {"subscript", "superscript"} <= marks:
                    err(p, "subscript và superscript không thể cùng áp dụng")
                color = n.get("color")
                if color is not None and not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
                    err(p, "color phải có dạng #RRGGBB")
            if t == "math":
                tex = n.get("tex", "")
                if tex.startswith("$") or tex.endswith("$"):
                    err(p, "nút math không được kèm $ bao ngoài")
            if t == "image_inline":
                check_fig(n, p)

    def check_fig(n, p):
        if figure_ids is not None and n.get("figure_id") not in figure_ids:
            err(p, f"figure_id {n.get('figure_id')} không có trong q_images")

    def check_keys(n, need, opt, p):
        keys = set(n) - {"type"}
        for k in need - keys:
            err(p, f"thiếu trường bắt buộc {k!r}")
        for k in keys - need - opt:
            err(p, f"trường lạ {k!r}")

    def check_block(nodes, path, table_depth=0):
        if not isinstance(nodes, list):
            return err(path, "content phải là mảng")
        for i, n in enumerate(nodes):
            p = f"{path}[{i}]"
            t = n.get("type")
            if t not in BLOCK:
                err(p, f"loại nút khối không hợp lệ: {t!r}")
                continue
            need, opt = BLOCK[t]
            check_keys(n, need, opt, p)
            if t == "paragraph":
                check_inline(n.get("content", []), p + ".content")
                if n.get("align", "left") not in ("left", "center", "right", "justify"):
                    err(p, f"align đoạn không hợp lệ: {n.get('align')!r}")
            elif t == "math_block":
                if "font_size" in n:
                    try:
                        font_size_points(n["font_size"])
                    except ValueError as exc:
                        err(p + ".font_size", str(exc))
                if n.get("tex", "").startswith("$"):
                    err(p, "math_block không được kèm $ bao ngoài")
            elif t == "table":
                check_table(n, p, table_depth + 1)
            elif t == "list":
                if "list_kind" in n and n["list_kind"] != "description":
                    err(p, "list_kind chỉ hỗ trợ description")
                if n.get("list_kind") == "description" and n.get("ordered", False) is not False:
                    err(p, "description phải có ordered=false")
                if "item_labels" in n:
                    labels = n["item_labels"]
                    if not isinstance(labels, list) or len(labels) != len(n.get("items", [])):
                        err(p, "item_labels phải là mảng có cùng số phần tử với items")
                    else:
                        for index, label in enumerate(labels):
                            lp = f"{p}.item_labels[{index}]"
                            if label is None:
                                continue
                            if not isinstance(label, list) or any(not isinstance(part, dict) for part in label):
                                err(lp, "nhãn phải là mảng inline hoặc null")
                            else:
                                check_inline(label, lp)
                if "label_format" in n and not isinstance(n["label_format"], str):
                    err(p, "label_format phải là chuỗi")
                # Signed starts, including zero, are valid source values.
                if "start" in n and (not isinstance(n["start"], int) or isinstance(n["start"], bool)):
                    err(p, "start phải là số nguyên, không phải bool")
                for j, item in enumerate(n.get("items", [])):
                    check_block(item, f"{p}.items[{j}]", table_depth)
            elif t == "image":
                check_fig(n, p)
            elif t == "columns":
                check_columns(n, p, table_depth)

    def check_columns(n, p, table_depth=0):
        columns = n.get("columns")
        if not isinstance(columns, list) or not columns:
            return err(p, "columns phải có ít nhất một cột")
        total = 0.0
        for i, column in enumerate(columns):
            cp = f"{p}.columns[{i}]"
            if not isinstance(column, dict):
                err(cp, "cột phải là object")
                continue
            extra = set(column) - {"width", "align", "valign", "content", "minipage", "table_caption"}
            if extra:
                err(cp, f"trường lạ: {sorted(extra)}")
            width = column.get("width")
            if not isinstance(width, (int, float)) or isinstance(width, bool) or not math.isfinite(width) or width <= 0:
                err(cp, f"width không hợp lệ: {width!r}")
            else:
                total += float(width)
            if column.get("align", "left") not in ("left", "center", "right"):
                err(cp, f"align không hợp lệ: {column.get('align')!r}")
            if column.get("valign", "top") not in ("top", "center", "bottom"):
                err(cp, f"valign không hợp lệ: {column.get('valign')!r}")
            if "minipage" in column:
                try:
                    validate_column_minipage(column)
                except PresentationSyntaxError as exc:
                    err(cp + ".minipage", str(exc))
            try:
                validate_table_caption(column)
            except PresentationSyntaxError as exc:
                err(cp + ".table_caption", str(exc))
            check_block(column.get("content", []), cp + ".content", table_depth)
        if total > 1.000001:
            err(p, f"tổng width các cột vượt 1: {total:g}")

    def check_table(n, p, depth=1):
        if depth > 3:
            err(p, "bảng lồng sâu quá 3 cấp")
            return
        rows = n.get("rows")
        if not isinstance(rows, list) or not rows:
            return err(p, "table phải có ít nhất một hàng")
        widths = set()
        carried = {}
        for r_i, row in enumerate(rows):
            occupied = {col for col, remaining in carried.items() if remaining > 0}
            next_carried = {
                col: remaining - 1
                for col, remaining in carried.items()
                if remaining > 1
            }
            cursor = 0
            for c_i, c in enumerate(row):
                cp = f"{p}.rows[{r_i}][{c_i}]"
                if not isinstance(c, dict) or "content" not in c:
                    err(cp, "ô bảng phải là {content: [...]}")
                    continue
                check_keys(c, {"content"}, {"colspan", "rowspan", "align", "tex_spacing"}, cp)
                if "tex_spacing" in c:
                    try:
                        validate_cell_spacing(c["tex_spacing"])
                    except ValueError as exc:
                        err(cp + ".tex_spacing", str(exc))
                if "align" in c and c["align"] not in ("l", "c", "r"):
                    err(cp, "cell align must be l, c or r")
                span = c.get("colspan", 1)
                if not isinstance(span, int) or span < 1:
                    err(cp, f"colspan không hợp lệ: {span!r}")
                    span = 1
                rowspan = c.get("rowspan", 1)
                if not isinstance(rowspan, int) or rowspan < 1:
                    err(cp, f"rowspan không hợp lệ: {rowspan!r}")
                    rowspan = 1
                while cursor in occupied:
                    cursor += 1
                for col in range(cursor, cursor + span):
                    if col in occupied:
                        err(cp, "ô chồng lên vùng rowspan của hàng trước")
                    occupied.add(col)
                    if rowspan > 1:
                        next_carried[col] = rowspan - 1
                cursor += span
                content = c["content"]
                if not isinstance(content, list):
                    err(cp + ".content", "content phải là mảng")
                else:
                    for item_i, item in enumerate(content):
                        item_path = f"{cp}.content[{item_i}]"
                        if isinstance(item, dict) and item.get("type") == "table":
                            check_keys(item, {"rows"}, {"align", "widths", "column_widths", "row_heights", "borders", "tex_spacing"}, item_path)
                            check_table(item, item_path, depth + 1)
                        elif isinstance(item, dict) and item.get("type") == "code_block":
                            check_keys(item, {"text"}, {"lang"}, item_path)
                        elif isinstance(item, dict) and item.get("type") in ("list", "columns", "image"):
                            check_block([item], item_path, depth)
                        elif not isinstance(item, dict):
                            err(item_path, "nút trong ô phải là object")
                        else:
                            check_inline([item], item_path)
            widths.add(max(occupied, default=-1) + 1)
            carried = next_carried
        if len(widths) > 1:
            err(p, f"các hàng có số cột khác nhau: {sorted(widths)}")
        if carried:
            err(p, "rowspan vượt quá số hàng của bảng")
        logical_width = next(iter(widths)) if len(widths) == 1 else None
        if "tex_spacing" in n:
            try:
                if logical_width is None:
                    raise ValueError("tex_spacing cần bảng có số cột hợp lệ")
                validate_table_spacing(n["tex_spacing"], logical_width, len(rows))
            except ValueError as exc:
                err(p + ".tex_spacing", str(exc))
        if "borders" in n and n["borders"] not in ("none", "grid"):
            err(p, "borders phải là none hoặc grid")
        align = n.get("align")
        if align is not None:
            if not isinstance(align, list) or any(a not in "lcr" for a in align):
                err(p, f"align không hợp lệ: {align!r}")
            elif widths and len(align) != next(iter(widths)):
                err(p, f"align có {len(align)} cột, bảng có {next(iter(widths))}")
        column_widths = n.get("widths")
        if column_widths is not None:
            if (
                not isinstance(column_widths, list)
                or logical_width is None
                or len(column_widths) != logical_width
                or any(not isinstance(value, (int, float)) or value <= 0 for value in column_widths)
            ):
                err(p, "widths phải là mảng số dương, đủ số cột")
            elif abs(sum(column_widths) - 1) > 0.001:
                err(p, "tổng widths của bảng phải bằng 1")
        source_widths = n.get("column_widths")
        if source_widths is not None and (
            not isinstance(source_widths, list)
            or logical_width is None
            or len(source_widths) != logical_width
            or any(value is not None and not valid_tex_dimension(value) for value in source_widths)
        ):
            err(p, "column_widths phải đủ số cột, mỗi giá trị là kích thước TeX hợp lệ hoặc null")
        row_heights = n.get("row_heights")
        if row_heights is not None and (
            not isinstance(row_heights, list)
            or len(row_heights) != len(rows)
            or any(not isinstance(value, (int, float)) or value <= 0 for value in row_heights)
        ):
            err(p, "row_heights phải là mảng số dương, đủ số hàng")

    # ---- gốc ----
    if not isinstance(doc, dict) or doc.get("type") != "doc":
        return ["gốc: phải là {type: 'doc', ...}"]
    check_keys(doc, {"content"}, {"side"}, "gốc")
    if "side" in doc and doc["side"] not in SIDES:
        err("gốc", f"side không hợp lệ: {doc['side']!r}")
    if doc.get("side") == "center":
        err("gốc", "side='center' là mặc định, không ghi vào cây")
    check_block(doc.get("content", []), "content")
    return errs


def check_layout_consistency(layout_type, side):
    """Bất biến 6, mục 12: cột layout_type và nhãn side phải khớp nhau."""
    lt = (layout_type or "normal").strip() or "normal"
    if lt == "normal" and side != "center":
        return f"layout_type='normal' nhưng side='{side}'"
    if lt.startswith("immini") and side not in ("left", "right"):
        return f"layout_type='{lt}' nhưng side='{side}'"
    return None
