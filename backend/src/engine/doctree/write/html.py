"""Bộ ghi: cây tài liệu -> HTML.

Dùng chung cho cả web lẫn bản dựng PDF từ HTML. Công thức mặc định để dạng
`\\(…\\)`/`\\[…\\]` cho KaTeX kiểu auto-render quét DOM. Nơi nào dùng cách nhúng
khác (dự án này dùng Temml qua `<span class="math">TEX</span>`, JS tự gọi
`temml.render`) thì truyền `math_fmt(tex, display) -> html` để ghi đè.

Ảnh `side` là `left`/`right` thì dùng `float`, tức **chữ trôi quanh ảnh** — đây
là ý định gốc. Bản `pdf_latex` sẽ khác vì `wrapfig` hỏng trong môi trường
`ex_test.sty`; khác biệt đó là cố ý, xem mục 2 của docs/chuan-hoa-du-lieu.md.
"""
import html as _html
import re
from contextvars import ContextVar
from ..figures import A4_REFERENCE_WIDTH_PT
from ..schema import TEX_DIMENSION_RE, valid_tex_dimension
from ..presentation import guard_column_presentation, UnsupportedPresentation
from ..font_sizes import font_size_points
from ..spacing import guard_spacing, table_horizontal_padding, table_row_gaps, vertical_spacing_points
from .html_minipage import minipage_height_intents, fixed_minipage_html


def _sized_html(node, body):
    if 'font_size' not in node:
        return body
    return f'<span style="font-size:{font_size_points(node["font_size"]):g}pt">{body}</span>'


_PAGE_TEXT_PT = 18.3 / 2.54 * 72  # A4 export: 1.5cm left + 1.2cm right.
_LINE_WIDTH = ContextVar("html_table_line_width", default=_PAGE_TEXT_PT)


def _source_width_css(value):
    if not valid_tex_dimension(value):
        return ""
    match = TEX_DIMENSION_RE.fullmatch(value.strip())
    if match.group("reference"):
        reference = _LINE_WIDTH.get() if match.group("reference") == "linewidth" else _PAGE_TEXT_PT
        if reference is None:
            raise UnsupportedPresentation("Không xác định được linewidth của ô bảng tự động chứa cột tương đối")
        return f'{float(match.group("relative") or 1) * reference:.12g}pt'
    number, unit = float(match.group("absolute")), match.group("unit")
    if unit == "bp":
        return f"{number * 96 / 72:g}px"
    if unit == "pt":
        return f"{number * 72 / 72.27:.12g}pt"
    return f"{number:g}{unit}"


def _cell_at_width(nodes, figures, math_fmt, width):
    token = _LINE_WIDTH.set(width)
    try:
        return cell_html(nodes, figures, math_fmt)
    finally:
        _LINE_WIDTH.reset(token)


def _column_at_width(column, figures, math_fmt):
    parent = _LINE_WIDTH.get()
    token = _LINE_WIDTH.set(parent * column["width"] if parent is not None else None)
    try:
        return block_html(column.get("content", []), figures, math_fmt)
    finally:
        _LINE_WIDTH.reset(token)


def _dimension_points(value):
    css = _source_width_css(value)
    if not css:
        return None
    match = re.fullmatch(r"([\d.]+)(cm|mm|in|pt|px)", css)
    return float(match[1]) * {"cm": 72 / 2.54, "mm": 72 / 25.4,
                             "in": 72, "pt": 1, "px": .75}[match[2]]

TAG_OF = {
    "bold": "strong",
    "italic": "em",
    "underline": "u",
    "highlight": "mark",
    "subscript": "sub",
    "superscript": "sup",
}


def _default_math(tex, display):
    return f"\\[{tex}\\]" if display else f"\\({tex}\\)"


def _img(fid, figures, cls="doc-figure"):
    row = (figures or {}).get(fid)
    if not row:
        return f'<span class="{cls} is-missing">[thiếu hình {fid}]</span>'
    w = row.get("width")
    if w is not None:
        # Không dùng CSS `%`: phần trăm sẽ lấy theo containing block (vùng chữ
        # đã trừ lề), trong khi q_images.width lấy theo TOÀN BỘ bề ngang A4.
        style = f' style="width:{float(w) * A4_REFERENCE_WIDTH_PT:.2f}pt"'
    elif row.get("native_width_pt") is not None:
        # Không có `width` (tỉ lệ) — nơi gọi (renderer.py) đã đọc đúng bề rộng
        # gốc của file (SVG: point ghi sẵn trong file; raster: pixel/DPI thật)
        # và quy ra pt — không dùng %, vì % là theo bề rộng trang, không phải
        # kích thước thật của ảnh.
        style = f' style="width:{row["native_width_pt"]:.1f}pt"'
    else:
        # Không đọc được kích thước gốc — nhúng thẳng, không bịa gì cả;
        # `.doc-figure-block img{max-width:100%}` đã chặn tràn trang.
        style = ""
    inline_svg = row.get("inline_svg")
    if inline_svg:
        # SVG nhúng thẳng thẻ <svg> (DOM gốc), KHÔNG qua <img src="data:...">
        # — Chromium in PDF (`page.pdf()`) âm thầm bỏ qua <img> nguồn SVG data
        # URI (đã kiểm chứng: DOM tải ảnh bình thường, chỉ riêng lúc IN PDF là
        # mất — PNG data URI thì in bình thường). Xem renderer.py::_html_figures.
        return f'<span class="{cls} doc-figure-svg"{style}>{inline_svg}</span>'
    src = _html.escape(row.get("storage_path") or "")
    return f'<img class="{cls}" src="{src}" alt=""{style}>'


def inline_html(nodes, figures=None, math_fmt=None):
    math_fmt = math_fmt or _default_math
    parts = []
    for n in nodes:
        guard_spacing(n)
        t = n["type"]
        if t == "text":
            s = _html.escape(n["text"])
            for mark in n.get("marks", []):
                tag = TAG_OF[mark]
                s = f"<{tag}>{s}</{tag}>"
            color = n.get("color")
            if color and re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
                s = f'<span style="color:{color}">{s}</span>'
            parts.append(_sized_html(n, s))
        elif t == "math":
            parts.append(_sized_html(n, math_fmt(_html.escape(n["tex"]), False)))
        elif t == "math_block":
            parts.append(_sized_html(n, f'<span class="doc-math-block">{math_fmt(_html.escape(n["tex"]), True)}</span>'))
        elif t == "hard_break":
            parts.append("<br>")
            gap = vertical_spacing_points(n["spacing_after"]) if "spacing_after" in n else 0
            if gap:
                parts.append(f'<span class="doc-line-gap" aria-hidden="true" style="display:block;height:{gap:.12g}pt;line-height:0"></span>')
        elif t == "image_inline":
            parts.append(_img(n["figure_id"], figures, "doc-figure-inline"))
    return "".join(parts)


def cell_html(nodes, figures=None, math_fmt=None):
    return "".join(
        block_html([node], figures, math_fmt)
        if node.get("type") in ("table", "code_block", "list", "columns", "image")
        else inline_html([node], figures, math_fmt)
        for node in (nodes or [])
    )


def _labeled_item_html(item, label, figures, math_fmt):
    """Prefix a label once, without mutating the stored item or block order."""
    prefix = list(label or [])
    if item and item[0].get("type") == "paragraph":
        content = prefix + ([{"type": "text", "text": " "}] if prefix and item[0].get("content") else [])
        first = {**item[0], "content": content + item[0]["content"]}
        return block_html([first, *item[1:]], figures, math_fmt)
    label_block = [{"type": "paragraph", "content": prefix}] if prefix else []
    return block_html([*label_block, *item], figures, math_fmt)


def block_html(nodes, figures=None, math_fmt=None):
    math_fmt = math_fmt or _default_math
    out = []
    for n in nodes:
        t = n["type"]
        if t == "paragraph":
            align = n.get("align", "left")
            style = f' style="text-align:{align}"' if align != "left" else ""
            out.append(f"<p{style}>{inline_html(n['content'], figures, math_fmt)}</p>")
        elif t == "math_block":
            out.append(f'<p class="doc-math">{_sized_html(n, math_fmt(_html.escape(n["tex"]), True))}</p>')
        elif t in ("image", "image_inline"):
            fid = _html.escape(str(n["figure_id"]), quote=True)
            out.append(f'<figure class="doc-figure-block" data-figure-id="{fid}">'
                       f'{_img(n["figure_id"], figures)}</figure>')
        elif t == "table":
            guard_spacing(n)
            horizontal_padding = table_horizontal_padding(n)
            row_gaps = table_row_gaps(n)
            border_mode = "none" if n.get("borders") == "none" else "grid"
            cell_border = "none" if border_mode == "none" else "1px solid #999"
            widths = n.get("widths") or []
            source_widths = n.get("column_widths") or []
            total = sum(widths) or 1
            styles = [f"{float(width) / total * 100:g}%" for width in widths]
            columns = ("<colgroup>" + "".join(
                f'<col style="width:{width}">' if width else "<col>" for width in styles
            ) + "</colgroup>") if styles else ""
            table_styles = ["width:100%;table-layout:fixed" if widths else "width:auto;table-layout:auto"]
            if border_mode == "none":
                table_styles.append("border:none")
            table_style = f' style="{";".join(table_styles)}"' if table_styles else ""
            rows = []
            heights = n.get("row_heights") or []
            occupied = set()
            for row_index, r in enumerate(n["rows"]):
                cells = []
                col_index = 0
                for c in r:
                    guard_spacing(c)
                    while (row_index, col_index) in occupied:
                        col_index += 1
                    occupied.update((y, x)
                        for y in range(row_index, row_index + int(c.get("rowspan", 1)))
                        for x in range(col_index, col_index + int(c.get("colspan", 1))))
                    column_align = (n.get("align") or [])[col_index:col_index + 1]
                    alignment = c.get("align") or (column_align[0] if column_align else "l")
                    css_align = {"l": "left", "c": "center", "r": "right"}.get(alignment, "left")
                    padding_style = ""
                    if horizontal_padding is not None:
                        left, right = horizontal_padding[(row_index, col_index)]
                        padding_style = f";padding-left:{left:.12g}pt;padding-right:{right:.12g}pt"
                    gap = row_gaps[row_index + int(c.get("rowspan", 1)) - 1]
                    if gap:
                        # Match .doc-table's existing 4px bottom inset; the
                        # variable permits a stylesheet to retain another base.
                        padding_style += f";padding-bottom:calc(var(--doc-cell-padding-bottom, 4px) + {gap:.12g}pt)"
                    span = int(c.get("colspan", 1))
                    declared = source_widths[col_index] if span == 1 and col_index < len(source_widths) else None
                    fixed_css = _source_width_css(declared) if declared and not widths else ""
                    content_width = _dimension_points(declared) if fixed_css else None
                    if widths and _LINE_WIDTH.get() is not None:
                        margin = sum(horizontal_padding[(row_index, col_index)]) if horizontal_padding is not None else 10.5
                        content_width = _LINE_WIDTH.get() * sum(widths[col_index:col_index + span]) / total - margin - (0 if border_mode == "none" else .75)
                    content = _cell_at_width(c["content"], figures, math_fmt, content_width)
                    if fixed_css:
                        # TeX p/m/b widths describe content, excluding cell padding.
                        content = f'<div class="doc-cell-fixed" style="width:{fixed_css};white-space:normal;overflow-wrap:normal;word-break:normal">{content}</div>'
                    wrapping = "normal" if widths or fixed_css else "nowrap"
                    col_index += int(c.get("colspan", 1))
                    colspan = f' colspan="{c["colspan"]}"' if c.get("colspan") else ""
                    rowspan = f' rowspan="{c["rowspan"]}"' if c.get("rowspan") else ""
                    cells.append(f'<td{colspan}{rowspan} style="border:{cell_border};text-align:{css_align}{padding_style};white-space:{wrapping};overflow-wrap:normal;word-break:normal">{content}</td>')
                height = heights[row_index] if row_index < len(heights) else None
                style = f' style="height:{float(height):g}px"' if height else ""
                rows.append(f"<tr{style}>" + "".join(cells) + "</tr>")
            out.append(f'<table class="doc-table" data-borders="{border_mode}"{table_style}>' + columns + "".join(rows) + "</table>")
        elif t == "list":
            labels = n.get("item_labels")
            if n.get("list_kind") == "description":
                items = "".join('<div class="doc-description-item">'
                                + _labeled_item_html(item, labels[index] if labels is not None else None, figures, math_fmt)
                                + '</div>' for index, item in enumerate(n["items"]))
                out.append('<div class="doc-description">' + items + '</div>')
            else:
                tag = "ol" if n.get("ordered") else "ul"
                items, counter = [], 0
                for index, item in enumerate(n["items"]):
                    label = labels[index] if labels is not None else None
                    if label is None:
                        counter += 1
                        items.append(f"<li>{block_html(item, figures, math_fmt)}</li>")
                    else:
                        value = f' value="{counter}"' if n.get("ordered") else ""
                        items.append(f'<li{value} style="list-style-type:none">'
                                     + _labeled_item_html(item, label, figures, math_fmt) + '</li>')
                out.append(f"<{tag}>" + "".join(items) + f"</{tag}>")
        elif t == "columns":
            height_intents = minipage_height_intents(n)
            if height_intents is None:
                for column in n["columns"]:
                    guard_column_presentation(column)
            widths = " ".join(f"{float(c['width']) * 100:g}%" for c in n["columns"])
            gap = float(n.get("gap", 0))
            cells = []
            for index, column in enumerate(n["columns"]):
                align = column.get("align", "left")
                valign = {"top": "start", "center": "center", "bottom": "end"}.get(
                    column.get("valign", "top"), "start"
                )
                body = _column_at_width(column, figures, math_fmt)
                if height_intents is not None and height_intents[index].height_points is not None:
                    body = fixed_minipage_html(height_intents[index], body)
                cells.append(
                    f'<div class="doc-column" style="text-align:{align};align-self:{valign}">'
                    f'{body}</div>'
                )
            out.append(
                '<div class="doc-columns" '
                f'style="display:grid;grid-template-columns:{widths};gap:{gap:g}%;'
                'break-inside:avoid;page-break-inside:avoid">'
                + "".join(cells) + "</div>"
            )
        elif t == "code_block":
            lang = _html.escape(n.get("lang") or "")
            out.append(f'<pre class="doc-code" data-lang="{lang}">'
                       f"<code>{_html.escape(n['text'])}</code></pre>")
    return "".join(out)


def doc_to_html(doc, figures=None, math_fmt=None):
    """Ruột một trường -> HTML.

    Khi `side` là `left`/`right`, ảnh được xuất TRƯỚC chữ — bất kể thứ tự lưu
    trong cây (bộ đọc luôn đặt nút ảnh ở cuối) — để `float` nổi đúng hàng đầu
    tiên thay vì rơi xuống dưới đoạn văn. Không tự bọc `<div class="doc-side-*">`
    nữa: gắn class đó lên khối chứa CẢ đáp án/lời giải là việc của nơi gọi
    (xem `renderer.py::_render_single_question`), để `float` còn ảnh hưởng
    tới cả phần sau đoạn văn đầu, không riêng nó."""
    nodes = doc.get("content", [])
    if doc.get("side") in ("left", "right"):
        imgs = [n for n in nodes if n["type"] in ("image", "image_inline")]
        rest = [n for n in nodes if n["type"] not in ("image", "image_inline")]
        nodes = imgs + rest
    return block_html(nodes, figures, math_fmt)


to_html = doc_to_html
