"""Bộ ghi: cây tài liệu -> `.docx`, dựng thẳng bằng `python-docx`.

Ảnh Word được dựng inline để có bố cục ổn định giữa các phiên bản Word. Với
 cây `side:left/right`, ảnh được đặt sau nội dung hỏi / trước các phương án
thay vì đổi thành `<wp:anchor>`: anchor ngoài luồng có thể làm vùng wrap lấn
lên câu trước dù XML neo đúng paragraph. Ảnh không có side giữ vị trí trong cây.
"""
import atexit
import contextvars
import hashlib
import io
import math
import os
import re
import shutil
import subprocess
import tempfile
from functools import wraps

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import (
    WD_CELL_VERTICAL_ALIGNMENT,
    WD_ROW_HEIGHT_RULE,
    WD_TABLE_ALIGNMENT,
)
from docx.oxml import OxmlElement
from docx.oxml import parse_xml
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.part import Part
from docx.shared import Inches, Pt, Cm, RGBColor, Twips


def _apply_paragraph_alignment(paragraph, node):
    paragraph.alignment = {
        "left": WD_ALIGN_PARAGRAPH.LEFT,
        "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT,
        "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
    }.get(node.get("align", "left"), WD_ALIGN_PARAGRAPH.LEFT)

from ..figures import A4_REFERENCE_WIDTH_IN, svg_native_width_in, resolve_image_file
from ..adapt import content_len, has_image
from .docx_minipage import (
    guard_docx_column_presentation, effective_docx_cell_valign, has_minipage_height,
)
from ..pagination import derive_columns_pagination
from ..font_sizes import font_size_points, docx_font_size_points
from ..spacing import guard_spacing, table_horizontal_padding, table_row_gaps, vertical_spacing_points
from .docx_math_omml import set_math_reference_size
from ..schema import TEX_DIMENSION_RE
from ..table_captions import validate_table_caption
from .table_layout import text_width, math_width, intrinsic_columns, column_overheads, allocate_column_widths
from .table_reflow import register_table_layout, cell_horizontal_border_inset, REGISTRY as TABLE_LAYOUT_REGISTRY
from .docx_pagination import apply_columns_pagination, validate_word_columns_intent
from .docx_table_caption import wrap_table_caption
from .docx_images import (
    minipage_image_scope, minipage_images_active, minipage_image_height_limit,
)
from ..read.tex_presentation import UnsupportedPresentation

TEXT_WIDTH_IN = 6.5      # vùng chữ; chỉ dùng cho cột/minipage
IMAGE_REFERENCE_WIDTH_IN = A4_REFERENCE_WIDTH_IN  # 8.2677in = toàn bộ A4

# Hệ tọa độ ngang của đáp án Word (cm). Tab stop trong Word được tính từ mép
# trái vùng chữ của trang, trong khi ký tự A bắt đầu sau `left_indent`. Vì vậy
# phải chia phần chiều rộng CÒN LẠI sau indent, không dùng lại 1/4 của toàn bộ
# vùng chữ (4.5625 cm) như trước.
DOCX_A4_WIDTH_CM = 21.0
DOCX_LEFT_MARGIN_CM = 1.5
DOCX_RIGHT_MARGIN_CM = 1.2
DOCX_OPTION_LEFT_INDENT_CM = 0.5
DOCX_TEXT_WIDTH_CM = DOCX_A4_WIDTH_CM - DOCX_LEFT_MARGIN_CM - DOCX_RIGHT_MARGIN_CM
DOCX_OPTION_WIDTH_CM = DOCX_TEXT_WIDTH_CM - DOCX_OPTION_LEFT_INDENT_CM


def _option_tab_positions_cm(columns):
    """Vị trí tuyệt đối của các cột 2..N trong vùng chữ Word."""
    column_width = DOCX_OPTION_WIDTH_CM / columns
    return tuple(
        DOCX_OPTION_LEFT_INDENT_CM + column_width * index
        for index in range(1, columns)
    )

_SVG_FALLBACK_DIR = contextvars.ContextVar("docx_svg_fallback_dir", default=None)
_STANDALONE_FALLBACK_DIR = None


def with_svg_fallback_cache(func):
    """Một cache PNG trên đĩa cho toàn bộ lượt xuất ZIP, tự xóa khi xong.

    Nhờ scope này, cùng một SVG xuất hiện trong đề gốc và 24 mã đảo chỉ được
    rasterize đúng một lần; cache chỉ giữ đường dẫn, không giữ PNG trong RAM.
    """
    @wraps(func)
    def wrapped(*args, **kwargs):
        with tempfile.TemporaryDirectory(prefix="docx-svg-fallback-") as cache_dir:
            token = _SVG_FALLBACK_DIR.set(cache_dir)
            try:
                return func(*args, **kwargs)
            finally:
                _SVG_FALLBACK_DIR.reset(token)
    return wrapped


def _resolve_path(row):
    """`storage_path` lưu trong CSDL là URL web (vd `/static/images/2026/08/
    xxx.svg`), KHÔNG phải đường dẫn file thật trên đĩa — phải resolve qua
    `doctree.figures.resolve_image_file` trước khi `add_picture()`/đọc file
    SVG, nếu không sẽ `FileNotFoundError` ngay khi xuất (đã gặp thật khi
    người dùng xuất đề qua web)."""
    path = row.get("storage_path") or ""
    if not path:
        return path
    resolved, _matched = resolve_image_file(path, [row])
    return resolved


def _standalone_fallback_dir():
    """Cache dự phòng cho các lời gọi render DOCX lẻ, ngoài luồng xuất ZIP."""
    global _STANDALONE_FALLBACK_DIR
    if _STANDALONE_FALLBACK_DIR is None:
        _STANDALONE_FALLBACK_DIR = tempfile.mkdtemp(prefix="docx-svg-standalone-")
        atexit.register(shutil.rmtree, _STANDALONE_FALLBACK_DIR, ignore_errors=True)
    return _STANDALONE_FALLBACK_DIR


def _svg_fallback_path(svg_path):
    """Tạo PNG fallback 300 DPI trên đĩa; không giữ bytes ảnh trong RAM."""
    stat = os.stat(svg_path)
    cache_key = hashlib.sha256(
        f"{os.path.abspath(svg_path)}|{stat.st_mtime_ns}|{stat.st_size}".encode()
    ).hexdigest()
    cache_dir = _SVG_FALLBACK_DIR.get() or _standalone_fallback_dir()
    png_path = os.path.join(cache_dir, f"{cache_key}.png")
    if os.path.isfile(png_path):
        return png_path

    magick = shutil.which("magick")
    if not magick:
        try:
            from resvg_py import svg_to_bytes
        except ImportError:
            # Windows convert.exe is a filesystem tool, not ImageMagick 6.
            if os.name == "posix":
                magick = shutil.which("convert")
        else:
            with open(svg_path, encoding="utf-8-sig") as source:
                # resvg-py defaults to zero dpi, invalid for Poppler's pt units.
                data = svg_to_bytes(svg_string=source.read(), dpi=96, zoom=300 / 96)
            with open(png_path, "wb") as target:
                target.write(data)
            return png_path
    if not magick:
        raise RuntimeError(
            f"Không thể chèn SVG vào DOCX vì thiếu ImageMagick: {svg_path}"
        )
    subprocess.run(
        [magick, "-density", "300", svg_path, png_path],
        check=True, capture_output=True, timeout=60,
    )
    return png_path


def _resolve_picture_source(resolved_path):
    """Nguồn cho ``python-docx.add_picture()``.

    Hàm cấp cao đó không đọc SVG, nên SVG dùng PNG 300 DPI trên đĩa làm
    ``a:blip``. Ngay sau đó `_attach_svg_to_picture()` gắn SVG nguyên bản
    bằng ``asvg:svgBlip`` để Word mới vẫn hiển thị vector.
    """
    if not resolved_path.lower().endswith(".svg"):
        return resolved_path
    return _svg_fallback_path(resolved_path)


def _attach_svg_to_picture(run, svg_path):
    """Gắn SVG vector vào ảnh PNG fallback vừa tạo bằng DrawingML Office.

    Word mới ưu tiên ``asvg:svgBlip``; phần ``a:blip`` do python-docx tạo
    vẫn là PNG fallback cho Word cũ/LibreOffice/trình xem web.
    """
    with open(svg_path, "rb") as source:
        svg_blob = source.read()
    svg_key = hashlib.sha256(svg_blob).hexdigest()

    # python-docx tự khử trùng PNG theo SHA1; Part SVG tự tạo cũng cần làm
    # tương tự để một hình lặp ở đề + lời giải không phình DOCX gấp đôi.
    svg_parts = getattr(run.part, "_exam_svg_parts", None)
    if svg_parts is None:
        svg_parts = {}
        run.part._exam_svg_parts = svg_parts
    svg_part = svg_parts.get(svg_key)
    if svg_part is None:
        package = run.part.package
        partname = package.next_partname("/word/media/image%d.svg")
        svg_part = Part(partname, "image/svg+xml", svg_blob, package)
        svg_parts[svg_key] = svg_part
    svg_rid = run.part.relate_to(svg_part, RT.IMAGE)

    blips = run._r.xpath(".//a:blip")
    if not blips:
        raise RuntimeError("Không tìm thấy a:blip để gắn SVG vào ảnh DOCX")
    blip = blips[0]
    ext_lst = blip.find(qn("a:extLst"))
    if ext_lst is None:
        ext_lst = OxmlElement("a:extLst")
        blip.append(ext_lst)
    ext_lst.append(parse_xml(
        '<a:ext xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:asvg="http://schemas.microsoft.com/office/drawing/2016/SVG/main" '
        'uri="{96DAC541-7B7A-43D3-8B79-37D633B846F1}">'
        f'<asvg:svgBlip r:embed="{svg_rid}"/>'
        '</a:ext>'
    ))


def _add_picture(run, resolved_path, width=None, *, max_width=None, max_height=None):
    """Chèn ảnh; riêng SVG dùng PNG fallback + SVG vector nguyên bản."""
    picture_source = _resolve_picture_source(resolved_path)
    if width is not None:
        shape = run.add_picture(picture_source, width=width)
    else:
        shape = run.add_picture(picture_source)
    if shape.width <= 0 or shape.height <= 0:
        raise UnsupportedPresentation("Ảnh có kích thước không hợp lệ")
    bounds = ((max_width, shape.width), (max_height, shape.height))
    if any(limit is not None and limit <= 0 for limit, _ in bounds):
        raise UnsupportedPresentation("Không còn vùng nội dung để đặt ảnh")
    scale = min([1.0] + [limit / value for limit, value in bounds if limit is not None])
    if scale < 1:
        shape.width = max(1, math.floor(shape.width * scale))
        shape.height = max(1, math.floor(shape.height * scale))
    if resolved_path.lower().endswith(".svg"):
        _attach_svg_to_picture(run, resolved_path)
    return run


def _pic_width_in(row, resolved_path=None):
    """`width` (tỉ lệ 0–1) -> số inch để truyền cho `add_picture()`.

    `None` — chưa đặt tỉ lệ — trả lại `None` luôn: với ảnh raster (PNG/JPG),
    không truyền `width=` thì `python-docx` tự đọc kích thước gốc qua PIL.
    Ảnh `.svg` (TikZ) thì PIL không mở được, nên phải tự đọc `width`/`viewBox`
    của chính file SVG (`svg_native_width_in`) rồi truyền `Inches(...)` tường
    minh — không có cách nào bỏ trống cho loại này.
    """
    w = row.get("width")
    if w is not None:
        return Inches(IMAGE_REFERENCE_WIDTH_IN * float(w))
    path = resolved_path if resolved_path is not None else _resolve_path(row)
    if path.lower().endswith(".svg"):
        return Inches(svg_native_width_in(path))
    return None


# Ảnh neo, chữ trôi

def float_picture(run, side="right", dist_pt=8):
    """Đổi ảnh inline trong `run` thành ảnh NEO có chữ trôi quanh."""
    drawing = run._r.find(qn("w:drawing"))
    inline = drawing[0]
    extent = inline.find(qn("wp:extent"))
    doc_pr = inline.find(qn("wp:docPr"))
    frame_pr = inline.find(qn("wp:cNvGraphicFramePr"))
    graphic = inline.find(qn("a:graphic"))

    emu = int(dist_pt * 12700)
    anchor = OxmlElement("wp:anchor")
    for k, v in {"distT": "0", "distB": "0", "distL": str(emu), "distR": str(emu),
                 "simplePos": "0", "relativeHeight": "2", "behindDoc": "0",
                 "locked": "0", "layoutInCell": "1", "allowOverlap": "1"}.items():
        anchor.set(k, v)

    sp = OxmlElement("wp:simplePos")
    sp.set("x", "0")
    sp.set("y", "0")
    anchor.append(sp)

    ph = OxmlElement("wp:positionH")
    ph.set("relativeFrom", "margin")
    al = OxmlElement("wp:align")
    al.text = side
    ph.append(al)
    anchor.append(ph)

    pv = OxmlElement("wp:positionV")
    pv.set("relativeFrom", "paragraph")
    off = OxmlElement("wp:posOffset")
    off.text = "0"
    pv.append(off)
    anchor.append(pv)

    anchor.append(extent)

    ee = OxmlElement("wp:effectExtent")
    for k in "ltrb":
        ee.set(k, "0")
    anchor.append(ee)

    wrap = OxmlElement("wp:wrapSquare")          # <- thứ làm chữ trôi quanh ảnh
    wrap.set("wrapText", "bothSides")
    anchor.append(wrap)

    anchor.append(doc_pr)
    if frame_pr is not None:
        anchor.append(frame_pr)
    anchor.append(graphic)

    drawing.remove(inline)
    drawing.append(anchor)


# Dựng nội dung


def _paragraph_property_sources(paragraph):
    sources = [paragraph._p.find(qn("w:pPr"))]
    style = paragraph.style
    while style is not None:
        sources.append(style.element.find(qn("w:pPr")))
        style = style.base_style
    defaults = paragraph.part.document.styles.element.find(qn("w:docDefaults"))
    if defaults is not None:
        properties = defaults.find(qn("w:pPrDefault"))
        sources.append(properties.find(qn("w:pPr")) if properties is not None else None)
    return [source for source in sources if source is not None]


def _contextual_paragraph_spacing(paragraph):
    for source in _paragraph_property_sources(paragraph):
        flag = source.find(qn("w:contextualSpacing"))
        if flag is not None:
            return flag.get(qn("w:val"), "1") not in ("0", "false", "off")
    return False


def _paragraph_space_points(paragraph, name):
    """Effective direct/style space; None means Word's zero default."""
    sources = _paragraph_property_sources(paragraph)
    spacing_sources = [source.find(qn("w:spacing")) for source in sources if source is not None]

    def inherited(attribute, default=None):
        for spacing in spacing_sources:
            if spacing is not None and spacing.get(qn("w:" + attribute)) is not None:
                return spacing.get(qn("w:" + attribute))
        return default

    edge = "after" if name == "space_after" else "before"
    if inherited(edge + "Autospacing", "0") not in ("0", "false", "off"):
        raise UnsupportedPresentation("Khoảng cách đoạn Word tự động chưa có giá trị nền tường minh")
    if float(inherited(edge + "Lines", "0")) != 0:
        raise UnsupportedPresentation("Khoảng cách đoạn Word theo dòng chưa có giá trị nền theo point")
    return float(inherited(edge, "0")) / 20


def _break_with_extra_space(paragraph, host, gap):
    if gap and host is None:
        raise UnsupportedPresentation("Khoảng cách sau ngắt dòng cần ngữ cảnh đoạn văn khi xuất Word")
    if host is None:
        paragraph.add_run().add_break()
        return paragraph
    following = host.add_paragraph()
    if gap:
        # Word uses the larger of the adjoining paragraph spaces, not their
        # sum. Add the retained extra to that existing boundary, preserving
        # direct/style spacing rather than assuming Normal has zero spacing.
        try:
            # contextualSpacing controls both edges of a paragraph. Clearing
            # it just to expose this gap could reactivate inherited spacing at
            # the preceding/following boundary, so do not rewrite that policy.
            if _contextual_paragraph_spacing(paragraph) or _contextual_paragraph_spacing(following):
                raise UnsupportedPresentation("Khoảng cách ngắt dòng với contextualSpacing của Word chưa được hỗ trợ")
            baseline = max(_paragraph_space_points(paragraph, "space_after"),
                           _paragraph_space_points(following, "space_before"))
        except UnsupportedPresentation:
            following._p.getparent().remove(following._p)
            raise
        paragraph.paragraph_format.space_after = Pt(baseline + gap)
        following.paragraph_format.space_before = Pt(0)
    return following

def add_inline(par, nodes, figures, math_batch=None, host=None):
    """`math_batch` — nếu truyền một list, node `math` sẽ được GHI VÀO đó
    dưới dạng `("inline", run, tex)` (bên cạnh việc vẫn dựng placeholder chữ
    nghiêng TeX thô như trước) để lượt 2 (`docx_math` điều phối sang
    `docx_math_omml`) thay bằng công thức OMML thật. Không truyền
    `math_batch` (None) thì giữ nguyên hành vi cũ —
    chỉ chữ nghiêng, dùng cho test/gọi lẻ không cần công thức thật.

    `host` — nơi chứa `par` (`doc`/ô bảng), có thể gọi `.add_paragraph()`.
    Nếu truyền: gặp `hard_break` (Shift+Enter trong cây) sẽ TÁCH hẳn thành
    MỘT ĐOẠN VĂN MỚI (`<w:p>`, Enter thật) thay vì chỉ xuống dòng trong CÙNG
    một đoạn (`<w:br/>`, Shift+Enter) — đúng yêu cầu người dùng. Lý do:
    `<w:br/>` bên trong một đoạn canh Justify (mặc định `setup_document`) bị
    Word tự kéo giãn từng dòng (trừ dòng cuối) cho đầy hết chiều ngang —
    thấy rõ ở phần "Lời giải" nhiều câu (vd câu có `hard_break` giữa các ý),
    chữ bị dãn ra trông rất xấu. Tách đoạn thật thì mỗi dòng là 1 đoạn ĐỘC
    LẬP, không còn bị dãn theo kiểu đó. KHÔNG truyền `host` (None) thì giữ
    `add_break()` cũ nếu không có khoảng cách thêm; khoảng cách dương ở nơi
    không có quyền tạo đoạn mới sẽ báo rõ chưa hỗ trợ. Trả về đoạn ĐANG DÙNG sau cùng, để caller
    nối tiếp nếu còn nội dung khác sau lời gọi này (xem `write_field`).
    """
    for n in nodes:
        guard_spacing(n)
        t = n["type"]
        if t == "text":
            marks = n.get("marks", [])
            # Cùng logic hard_break bên dưới — nếu chuỗi lỡ có `\n` thô (vd
            # dữ liệu import cũ) thì coi như một lần ngắt mềm nữa, xử lý
            # nhất quán (tách đoạn nếu có host, không thì `<w:br/>`).
            lines = n["text"].split("\n")
            for i, line in enumerate(lines):
                if i > 0:
                    if host is not None:
                        par = host.add_paragraph()
                    else:
                        par.add_run().add_break()
                r = par.add_run(line)
                if 'font_size' in n:
                    r.font.size = Pt(docx_font_size_points(font_size_points(n['font_size'])))
                r.bold = "bold" in marks
                r.italic = "italic" in marks
                r.underline = "underline" in marks
                if "subscript" in marks:
                    r.font.subscript = True
                elif "superscript" in marks:
                    r.font.superscript = True
                color = n.get("color")
                if color and re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
                    r.font.color.rgb = RGBColor.from_string(color[1:].upper())
        elif t == "math":
            # Placeholder chữ nghiêng TeX thô — lượt 2 thay bằng OMML thật
            # nếu `math_batch` được truyền; là bản hiển thị CUỐI CÙNG nếu
            # không (hoặc nếu pandoc lỗi ở lượt 2, xem `render_exam_docx`).
            r = par.add_run(n["tex"])
            r.italic = True
            r.font.name = "Cambria Math"
            if 'font_size' in n:
                set_math_reference_size(r, font_size_points(n['font_size']))
            if math_batch is not None:
                math_batch.append(("inline", r, n["tex"]))
        elif t == "math_block":
            if host is not None:
                par = host.add_paragraph()
                r = par.add_run(n["tex"])
                r.italic = True
                r.font.name = "Cambria Math"
                if 'font_size' in n:
                    set_math_reference_size(par, font_size_points(n['font_size']))
                if math_batch is not None:
                    math_batch.append(("display", par, n["tex"]))
            else:
                r = par.add_run(n["tex"])
                r.italic = True
                r.font.name = "Cambria Math"
                if 'font_size' in n:
                    set_math_reference_size(r, font_size_points(n['font_size']))
        elif t == "hard_break":
            gap = vertical_spacing_points(n["spacing_after"]) if "spacing_after" in n else 0
            par = _break_with_extra_space(par, host, gap)
        elif t == "image_inline":
            row = (figures or {}).get(n["figure_id"])
            if row and row.get("storage_path"):
                path = _resolve_path(row)
                w = _pic_width_in(row, resolved_path=path)
                if host is not None and hasattr(host, "_tc") and w is not None:
                    w = Twips(min(w.twips, _host_width_twips(host)))
                bounds = {}
                if minipage_images_active():
                    from .docx_minipage_frames import is_exact_qa_active
                    if not is_exact_qa_active():
                        if host is None:
                            raise UnsupportedPresentation("Ảnh minipage thiếu vùng chứa để giới hạn kích thước")
                        bounds["max_width"] = Twips(_host_width_twips(host))
                        bounds["max_height"] = minipage_image_height_limit(
                            par, _paragraph_space_points, _paragraph_property_sources,
                        )
                _add_picture(par.add_run(), path, width=w, **bounds)
    return par


def add_blocks(host, nodes, figures, math_batch=None):
    for n in nodes:
        t = n["type"]
        if t == "paragraph":
            paragraph = host.add_paragraph()
            _apply_paragraph_alignment(paragraph, n)
            add_inline(paragraph, n["content"], figures, math_batch, host=host)
        elif t == "math_block":
            p = host.add_paragraph()
            # Căn TRÁI (không phải giữa) — khớp hành vi ép-trái công thức
            # khối của bộ cũ (`word_exporter.py:691-732`, oMathPara mặc định
            # Word/pandoc căn giữa nhưng bộ cũ luôn ép về trái cho khớp bố
            # cục đề thi). Writer `docx_math_omml` áp lại đúng việc này lên
            # chính OMML thật ở lượt 2.
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p.add_run(n["tex"]).italic = True
            if 'font_size' in n:
                set_math_reference_size(p, font_size_points(n['font_size']))
            if math_batch is not None:
                math_batch.append(("display", p, n["tex"]))
        elif t == "code_block":
            p = host.add_paragraph()
            run = p.add_run(n.get("text", ""))
            run.font.name = "Consolas"
        elif t == "image":
            p = host.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            add_inline(p, [{"type": "image_inline", "figure_id": n["figure_id"]}], figures, math_batch, host=host)
        elif t == "table":
            add_table(host, n, figures, math_batch)
        elif t == "list":
            add_list(host, n, figures, math_batch)
        elif t == "columns":
            add_columns(host, n, figures, math_batch)


def _page_width_twips(host):
    section = host.part.document.sections[-1]
    return int((section.page_width - section.left_margin - section.right_margin) / 635)


def _host_width_twips(host):
    """Usable width of the document or cell, including inherited cell margins."""
    if not hasattr(host, "_tc"):
        return max(1, _page_width_twips(host))
    width = host.width
    if width is None:
        raise ValueError("table cell must have a resolved width before adding content")
    table = host._parent
    sources = [host._tc.get_or_add_tcPr().find(qn("w:tcMar")),
               table._tbl.tblPr.find(qn("w:tblCellMar"))]
    style = table.style
    while style is not None:
        props = style.element.find(qn("w:tblPr"))
        sources.append(props.find(qn("w:tblCellMar")) if props is not None else None)
        style = style.base_style
    def margin(edge, logical):
        for source in sources:
            if source is None:
                continue
            value = source.find(qn("w:" + logical))
            if value is None:
                value = source.find(qn("w:" + edge))
            if value is not None:
                return int(value.get(qn("w:w"), "0"))
        return 108  # Word's default 0.075 inch left/right table-cell padding.
    available = math.floor(width.twips - margin("left", "start") - margin("right", "end")
                           - _cell_border_inset_twips(host))
    if available <= 0:
        raise UnsupportedPresentation("Lề và viền ô bảng không còn vùng nội dung")
    return available


def _cell_border_inset_twips(cell):
    table = cell._parent
    styles = {}
    style = table.style
    while style is not None:
        styles[style.style_id] = style.element
        style = style.base_style
    return cell_horizontal_border_inset(cell._tc, table._tbl, styles)


def _source_width_twips(value, available, page_width):
    match = TEX_DIMENSION_RE.fullmatch(value.strip())
    if match is None:
        raise ValueError(f"unsupported source table width: {value!r}")
    if match.group("absolute"):
        units = {"cm": 1440 / 2.54, "mm": 1440 / 25.4, "in": 1440,
                 "pt": 1440 / 72.27, "bp": 20}
        return float(match.group("absolute")) * units[match.group("unit")]
    reference = available if match.group("reference") == "linewidth" else page_width
    return float(match.group("relative") or 1) * reference


def _table_placements(node):
    occupied, placements, count = set(), [], 0
    for row_index, row in enumerate(node.get("rows", [])):
        col = 0
        for cell in row:
            while (row_index, col) in occupied:
                col += 1
            span, height = int(cell.get("colspan", 1)), int(cell.get("rowspan", 1))
            placements.append((row_index, col, cell, height, span))
            occupied.update((y, x) for y in range(row_index, row_index + height)
                            for x in range(col, col + span))
            count = max(count, col + span)
            col += span
    return placements, count


def _content_width_twips(nodes, figures, points=12, font_name="Times New Roman", padding=216):
    """Natural unwrapped width; text is measured, math uses semantic estimates."""
    maximum, line = 0.0, 0.0
    for item in nodes:
        kind = item.get("type")
        effective_points = font_size_points(item['font_size']) if 'font_size' in item else points
        if kind == "text":
            line += text_width(item.get("text", ""), effective_points, item.get("marks", ()), font_name)
        elif kind in ("math", "math_block"):
            line += math_width(item.get("tex", ""), effective_points)
        elif kind in ("image", "image_inline"):
            row = (figures or {}).get(item.get("figure_id"), {})
            try:
                width = _pic_width_in(row)
                line += float(width) / 635 if width else 1152
            except (OSError, ValueError, KeyError):
                line += 1152
        elif kind == "hard_break":
            maximum, line = max(maximum, line), 0
        else:
            maximum, line = max(maximum, line), 0
            measure = lambda content: _content_width_twips(content, figures, points, font_name, padding)
            if kind == "table":
                placements, count = _table_placements(item)
                # The child has its own Table Grid/borderless box. Its margins
                # must not accidentally include the parent's border twice.
                border = 0 if item.get("borders") == "none" else 10
                nested_padding = table_horizontal_padding(item)
                budget = (lambda placement: sum(nested_padding[(placement[0], placement[1])]) * 20 + border + 2) \
                    if nested_padding is not None else None
                default_budget = padding + border + 2
                overheads = column_overheads(placements, count, default_budget, budget)
                fixed = {}
                for i, value in enumerate(item.get("column_widths") or []):
                    if value and i < count:
                        match = TEX_DIMENSION_RE.fullmatch(value.strip())
                        if match and match.group("absolute"):
                            fixed[i] = _source_width_twips(value, 0, 0) + overheads[i]
                widths = intrinsic_columns(placements, count, measure,
                    padding=default_budget, fixed_widths=fixed, cell_padding=budget)
                score = sum(widths)
            elif kind == "list":
                score = max((measure(blocks) for blocks in item.get("items", [])), default=0) + 288
            elif kind == "columns":
                score = sum(measure(column.get("content", [])) for column in item.get("columns", []))
            elif kind == "paragraph":
                score = measure(item.get("content", []))
            else:
                score = text_width(item.get("text", ""), points, font_name=font_name)
            maximum = max(maximum, score)
    return max(maximum, line)


def _resolve_table_widths(node, weights, available, page_width, overheads=None):
    """User ratios > declared TeX widths > estimates for unspecified columns."""
    overheads = overheads or [0] * len(weights)
    fixed = {i: _source_width_twips(value, available, page_width) + overheads[i]
             for i, value in enumerate(node.get("column_widths") or []) if value}
    return [Twips(value) for value in allocate_column_widths(weights, available,
        fixed_widths=fixed, manual=node.get("widths"))]


def _set_table_grid(table, widths):
    for column, width in zip(table._tbl.tblGrid.gridCol_lst, widths):
        column.set(qn("w:w"), str(width.twips))
    for row in table.rows:
        for cell, width in zip(row.cells, widths):
            cell.width = width
    table_width = table._tbl.tblPr.find(qn("w:tblW"))
    if table_width is not None:
        table_width.set(qn("w:w"), str(sum(width.twips for width in widths)))
        table_width.set(qn("w:type"), "dxa")


def add_columns(host, node, figures, math_batch=None):
    """Write source-bounded columns, rolling back an unsupported keep request."""
    from .docx_minipage_frames import try_write_height_columns
    if try_write_height_columns(host, node, figures, math_batch):
        return
    columns = node.get("columns", [])
    if not columns:
        return
    intent = derive_columns_pagination(node)
    validate_word_columns_intent(intent)
    for column in columns:
        guard_docx_column_presentation(column)
        validate_table_caption(column)

    container = host._tc if hasattr(host, "_tc") else host.element.body
    original_children = tuple(container)
    missing = object()
    registry = getattr(host.part, TABLE_LAYOUT_REGISTRY, missing)
    registry_length = len(registry) if isinstance(registry, list) else 0
    batch_length = len(math_batch) if math_batch is not None else 0
    try:
        table = _write_columns(host, node, figures, math_batch)
        apply_columns_pagination(table, intent, host, source_columns=columns)
    except Exception:
        # Nested failures may already have removed their own tables. Remove
        # every new direct child, including a cell's mandatory trailing p.
        for child in list(container):
            if child not in original_children:
                container.remove(child)
        if registry is missing:
            if hasattr(host.part, TABLE_LAYOUT_REGISTRY):
                delattr(host.part, TABLE_LAYOUT_REGISTRY)
        elif isinstance(registry, list):
            del registry[registry_length:]
            setattr(host.part, TABLE_LAYOUT_REGISTRY, registry)
        else:
            setattr(host.part, TABLE_LAYOUT_REGISTRY, registry)
        if math_batch is not None:
            del math_batch[batch_length:]
        raise


def _write_columns(host, node, figures, math_batch=None):
    """Dựng columns bằng bảng bố cục không viền; cho phép bảng lồng trong ô."""
    columns = node.get("columns", [])
    table = host.add_table(rows=1, cols=len(columns))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False

    tbl_borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        border = OxmlElement(f"w:{edge}")
        border.set(qn("w:val"), "nil")
        tbl_borders.append(border)
    table._tbl.tblPr.append(tbl_borders)

    align_of = {
        "left": WD_ALIGN_PARAGRAPH.LEFT,
        "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT,
    }
    available = _host_width_twips(host)
    proportions = [float(column["width"]) for column in columns]
    scale = max(1.0, sum(proportions))
    widths = [Twips(max(1, int(available * value / scale))) for value in proportions]
    _set_table_grid(table, widths)
    register_table_layout(host, table, {"widths": proportions,
        "_width_fraction": min(1.0, sum(proportions))}, available, _page_width_twips(host))
    for cell, column, width in zip(table.rows[0].cells, columns, widths):
        cell.width = width
        tc_w = cell._tc.get_or_add_tcPr().get_or_add_tcW()
        tc_w.set(qn("w:w"), str(int(width.twips)))
        tc_w.set(qn("w:type"), "dxa")
        cell.vertical_alignment = {
            "top": WD_CELL_VERTICAL_ALIGNMENT.TOP,
            "center": WD_CELL_VERTICAL_ALIGNMENT.CENTER,
            "bottom": WD_CELL_VERTICAL_ALIGNMENT.BOTTOM,
        }.get(effective_docx_cell_valign(column), WD_CELL_VERTICAL_ALIGNMENT.TOP)
        # Paragraph bắt buộc sẵn có trong cell: giữ nhưng triệt khoảng cách;
        # nội dung block (kể cả bảng dữ liệu) được thêm ngay sau nó.
        first = cell.paragraphs[0]
        first.alignment = align_of.get(column.get("align", "left"))
        first.paragraph_format.space_before = Pt(0)
        first.paragraph_format.space_after = Pt(0)
        with minipage_image_scope("minipage" in column):
            add_blocks(cell, column.get("content", []), figures, math_batch)
        if column.get("content") and first._p.getparent() is not None:
            first._p.getparent().remove(first._p)
        for paragraph in cell.paragraphs:
            paragraph.alignment = align_of.get(column.get("align", "left"))
        wrap_table_caption(cell, column, _host_width_twips(cell), _page_width_twips(cell))
    return table


_LIST_DEPTHS = contextvars.ContextVar("docx_list_depths", default=(0, 0))


def _plain_list_paragraph(host):
    """Only list-owned text paragraphs use this flat layout, never table cells."""
    paragraph = host.add_paragraph(style="Normal")
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    paragraph.paragraph_format.left_indent = Pt(0)
    paragraph.paragraph_format.right_indent = Pt(0)
    paragraph.paragraph_format.first_line_indent = Pt(0)
    props = paragraph._p.get_or_add_pPr()
    for tag in ("w:numPr", "w:tabs"):
        child = props.find(qn(tag))
        if child is not None:
            props.remove(child)
    return paragraph


class _ListInlineHost:
    """Scope hard-break paragraphs from add_inline to the current plain list."""
    def __init__(self, host):
        self.host = host

    def add_paragraph(self, *args, **kwargs):
        return _plain_list_paragraph(self.host)

    def __getattr__(self, name):
        return getattr(self.host, name)


def add_list(host, node, figures, math_batch=None, level=0):
    """Write actual marker text, without Word numbering, tabs or hanging indents.

    ``level`` remains accepted for callers, but mixed nesting is determined by
    separate enumerate/itemize context depths. Description increases neither.
    Global LaTeX list definitions cannot be inferred from a TreeDoc node.
    """
    from .docx_list_labels import ListLabelError, marker_for_item

    enum_depth, item_depth = _LIST_DEPTHS.get()
    description = node.get("list_kind") == "description"
    ordered = bool(node.get("ordered")) and not description
    if ordered:
        enum_depth += 1
    elif not description:
        item_depth += 1
    token = _LIST_DEPTHS.set((enum_depth, item_depth))
    try:
        counter = node.get("start", 1)
        if not isinstance(counter, int) or isinstance(counter, bool):
            raise ListLabelError("List start must be an integer, not bool")
        labels = node.get("item_labels")
        if labels is not None and (not isinstance(labels, list) or len(labels) != len(node.get("items", []))):
            raise ListLabelError("item_labels must match the number of items")
        inline_host = _ListInlineHost(host)
        for index, item in enumerate(node.get("items", [])):
            explicit = labels[index] if labels is not None else None
            if explicit is not None:
                marker = explicit
            else:
                marker = marker_for_item(node, counter, enum_depth, item_depth)
                if ordered:
                    counter += 1
            remaining = item
            if item and item[0].get("type") == "paragraph":
                paragraph = _plain_list_paragraph(host)
                content = [*marker]
                if marker and item[0].get("content"):
                    content.append({"type": "text", "text": " "})
                content.extend(item[0].get("content", []))
                add_inline(paragraph, content, figures, math_batch, host=inline_host)
                remaining = item[1:]
            elif marker or not item:
                paragraph = _plain_list_paragraph(host)
                add_inline(paragraph, marker, figures, math_batch, host=inline_host)
            for block in remaining:
                kind = block.get("type")
                if kind == "paragraph":
                    paragraph = _plain_list_paragraph(host)
                    add_inline(paragraph, block.get("content", []), figures, math_batch, host=inline_host)
                elif kind == "list":
                    add_list(host, block, figures, math_batch, level=level + 1)
                else:
                    # Preserve source block order and existing math/table/image
                    # rendering. Do not normalize paragraphs inside their cells.
                    add_blocks(host, [block], figures, math_batch)
    finally:
        _LIST_DEPTHS.reset(token)


def _set_cell_horizontal_padding(cell, left_points, right_points):
    """Use explicit logical/physical margins before measuring nested content."""
    left, right = round(left_points * 20), round(right_points * 20)
    if cell.width is None or left + right >= cell.width.twips:
        raise ValueError("Khoảng đệm ngang không còn vùng nội dung trong ô bảng Word")
    properties = cell._tc.get_or_add_tcPr()
    margins = properties.find(qn("w:tcMar"))
    if margins is None:
        margins = OxmlElement("w:tcMar")
        properties.insert_element_before(margins, "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark")
    order = ("top", "left", "start", "bottom", "right", "end")
    for name, value in (("left", left), ("start", left), ("right", right), ("end", right)):
        edge = margins.find(qn("w:" + name))
        if edge is None:
            edge = OxmlElement("w:" + name)
        if edge.getparent() is margins:
            margins.remove(edge)
        following = {qn("w:" + tag) for tag in order[order.index(name) + 1:]}
        position = next((index for index, child in enumerate(margins) if child.tag in following), len(margins))
        margins.insert(position, edge)
        edge.set(qn("w:w"), str(value))
        edge.set(qn("w:type"), "dxa")


def _add_cell_bottom_padding(cell, gap):
    """Add one row-boundary gap without replacing inherited cell margins."""
    properties = cell._tc.get_or_add_tcPr()
    table = cell._parent
    sources = [properties.find(qn("w:tcMar")), table._tbl.tblPr.find(qn("w:tblCellMar"))]
    style = table.style
    while style is not None:
        table_properties = style.element.find(qn("w:tblPr"))
        sources.append(table_properties.find(qn("w:tblCellMar")) if table_properties is not None else None)
        style = style.base_style
    baseline = 0
    for source in sources:
        edge = source.find(qn("w:bottom")) if source is not None else None
        if edge is not None:
            if edge.get(qn("w:type"), "dxa") != "dxa":
                raise UnsupportedPresentation("Lề dưới ô bảng Word không dùng đơn vị dxa")
            baseline = int(edge.get(qn("w:w"), "0"))
            break
    margins = properties.find(qn("w:tcMar"))
    if margins is None:
        margins = OxmlElement("w:tcMar")
        properties.insert_element_before(margins, "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark")
    edge = margins.find(qn("w:bottom"))
    if edge is None:
        edge = OxmlElement("w:bottom")
        following = {qn("w:right"), qn("w:end")}
        position = next((index for index, child in enumerate(margins) if child.tag in following), len(margins))
        margins.insert(position, edge)
    edge.set(qn("w:w"), str(baseline + round(gap * 20)))
    edge.set(qn("w:type"), "dxa")


def add_table(host, node, figures, math_batch=None):
    guard_spacing(node)
    horizontal_padding = table_horizontal_padding(node)
    row_gaps = table_row_gaps(node)
    occupied = {}
    placements = []
    ncol = 0
    for r_idx, row_data in enumerate(node["rows"]):
        cursor = 0
        for cell_data in row_data:
            guard_spacing(cell_data)
            while (r_idx, cursor) in occupied:
                cursor += 1
            colspan = int(cell_data.get("colspan", 1))
            rowspan = int(cell_data.get("rowspan", 1))
            placements.append((r_idx, cursor, cell_data, rowspan, colspan))
            for rr in range(r_idx, r_idx + rowspan):
                for cc in range(cursor, cursor + colspan):
                    occupied[(rr, cc)] = True
            cursor += colspan
        ncol = max(ncol, cursor, max((c + 1 for (r, c) in occupied if r == r_idx), default=0))
    t = host.add_table(rows=len(node["rows"]), cols=ncol)
    t.style = "Table Grid"
    if node.get("borders") == "none":
        # Override inherited Table Grid edges, including internal cell rules.
        properties = t._tbl.tblPr
        borders = properties.find(qn("w:tblBorders"))
        if borders is None:
            borders = OxmlElement("w:tblBorders")
            properties.append(borders)
        for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
            element = OxmlElement(f"w:{edge}")
            element.set(qn("w:val"), "nil")
            borders.append(element)
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    normal = host.part.document.styles["Normal"].font
    points = normal.size.pt if normal.size is not None else 12
    font_name = normal.name or "Times New Roman"
    sample_cell = t.cell(0, 0)
    border = _cell_border_inset_twips(sample_cell)
    padding = sample_cell.width.twips - _host_width_twips(sample_cell) - border
    # Shared border-centreline geometry plus two twips of integer-rounding room.
    available, page_width = _host_width_twips(host), _page_width_twips(host)
    budget = (lambda placement: sum(horizontal_padding[(placement[0], placement[1])]) * 20
              + _cell_border_inset_twips(t.cell(placement[0], placement[1])) + 2) \
        if horizontal_padding is not None else None
    default_budget = padding + border + 2
    overheads = column_overheads(placements, ncol, default_budget, budget)
    fixed = {i: _source_width_twips(value, available, page_width) + overheads[i]
             for i, value in enumerate(node.get("column_widths") or []) if value}
    weights = intrinsic_columns(placements, ncol,
        lambda content: _content_width_twips(content, figures, points, font_name, padding),
        default_budget, fixed_widths=fixed, cell_padding=budget)
    widths = _resolve_table_widths(node, weights, available, page_width, overheads)
    _set_table_grid(t, widths)
    register_table_layout(host, t, node, available, page_width, overheads)
    for index, height in enumerate(node.get("row_heights") or []):
        if index >= len(t.rows):
            break
        t.rows[index].height = Pt(float(height) * 0.75)
        t.rows[index].height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
    for r_idx, col, cell_data, rowspan, colspan in placements:
        cell = t.cell(r_idx, col)
        if rowspan > 1 or colspan > 1:
            cell = cell.merge(t.cell(r_idx + rowspan - 1, col + colspan - 1))
        if horizontal_padding is not None:
            _set_cell_horizontal_padding(cell, *horizontal_padding[(r_idx, col)])
        cell.text = ""
        source_align = cell_data.get("align") or (node.get("align") or [])[col:col + 1]
        if isinstance(source_align, list):
            source_align = source_align[0] if source_align else "l"
        alignment = {"l": WD_ALIGN_PARAGRAPH.LEFT, "c": WD_ALIGN_PARAGRAPH.CENTER,
                     "r": WD_ALIGN_PARAGRAPH.RIGHT}.get(source_align, WD_ALIGN_PARAGRAPH.LEFT)
        paragraph = cell.paragraphs[0]
        paragraph_used = False
        for item in cell_data["content"]:
            if item.get("type") == "table":
                if not paragraph_used and not paragraph.text and paragraph._p.getparent() is not None:
                    paragraph._p.getparent().remove(paragraph._p)
                add_table(cell, item, figures, math_batch)
                paragraph = cell.paragraphs[-1]
                paragraph_used = False
            elif item.get("type") == "code_block":
                if paragraph_used:
                    paragraph = cell.add_paragraph()
                run = paragraph.add_run(item.get("text", ""))
                run.font.name = "Consolas"
                paragraph_used = True
            elif item.get("type") in ("list", "columns", "image"):
                add_blocks(cell, [item], figures, math_batch)
                paragraph = cell.add_paragraph()
                paragraph_used = False
            else:
                paragraph = add_inline(paragraph, [item], figures, math_batch, host=cell)
                paragraph_used = True
        # Direct paragraphs only: nested tables retain their own column alignment.
        for direct_paragraph in cell.paragraphs:
            direct_paragraph.alignment = alignment
        gap = row_gaps[r_idx + rowspan - 1]
        if gap:
            _add_cell_bottom_padding(cell, gap)


def write_field(doc, tree, figures, lead=None, math_batch=None,
                defer_side_images=False, lead_indent_cm=None):
    """Ghi ruột một trường.

    Ảnh của cây `side:left/right` không còn dựng thành `wp:anchor`: lấy chúng
    khỏi vị trí đầu cây và dựng inline căn giữa ở cuối trường. Riêng đề bài
    của một câu truyền `defer_side_images=True` để caller chèn ảnh ngay SAU
    nội dung hỏi nhưng TRƯỚC các phương án. Ảnh của cây không có side vẫn đi qua
    `add_blocks` đúng vị trí vốn có trong cây.

    Trả về danh sách image node đang hoãn (rỗng nếu đã dựng tại chỗ)."""
    side = tree.get("side", "center")
    floating = side in ("left", "right")
    blocks = [n for n in tree.get("content", [])
              if not (floating and n["type"] == "image")]
    figs = [n for n in tree.get("content", []) if n["type"] == "image"] if floating else []

    first = None
    if (blocks and blocks[0]["type"] == "paragraph") or lead:
        first = doc.add_paragraph()

    if first is not None:
        if lead_indent_cm is not None:
            first.paragraph_format.left_indent = Cm(lead_indent_cm)
        if lead:
            first.add_run(lead).bold = True
        if blocks and blocks[0]["type"] == "paragraph":
            _apply_paragraph_alignment(first, blocks[0])
            add_inline(first, blocks[0]["content"], figures, math_batch, host=doc)
            blocks = blocks[1:]

    add_blocks(doc, blocks, figures, math_batch)
    if figs and not defer_side_images:
        add_blocks(doc, figs, figures, math_batch)
        return []
    return figs


def _write_option_body(p, opt, figures, math_batch=None, host=None):
    content_doc = opt["content_doc"]
    unsupported = [block.get("type") for block in content_doc["content"]
                   if block.get("type") not in ("paragraph", "image")]
    if unsupported:
        raise UnsupportedPresentation(
            "Word chưa hỗ trợ khối %s trong phương án; không thể bỏ nội dung khi xuất"
            % ", ".join(str(kind) for kind in unsupported)
        )
    for b in content_doc["content"]:
        if b["type"] == "paragraph":
            _apply_paragraph_alignment(p, b)
            p = add_inline(p, b["content"], figures, math_batch, host=host)
        elif b["type"] == "image":
            # Trong phương án, ảnh block vẫn phải nằm NGAY SAU nhãn A/B/C/D
            # để layout 2/4 cột ra dạng:
            #   A. [ảnh] <TAB> B. [ảnh]
            # Không dùng add_blocks() vì nó sẽ tạo paragraph mới và phá hàng
            # tab của các phương án đang nằm cạnh nhau.
            add_inline(
                p,
                [{"type": "image_inline", "figure_id": b["figure_id"]}],
                figures,
                math_batch,
                host=None,
            )


def _add_mc_options(doc, opts, layout_type, figures, show_answers=False, math_batch=None):
    """A/B/C/D — tự chọn 1/2/4 phương án mỗi dòng theo độ dài/có ảnh hay
    không (hoặc ép qua `layout_type`), dùng TAB STOP THẬT của python-docx —
    không cần marker `[TAB2]`/`[TAB4]` như bộ cũ (bộ cũ cần marker để sống
    sót qua pandoc; ở đây dựng trực tiếp bằng python-docx nên không cần).
    Ngưỡng độ dài khớp `word_exporter.py:227-239`.
    """
    if not opts:
        return
    has_img = any(has_image(o["content_doc"]) for o in opts)
    max_len = max((content_len(o["content_doc"]) for o in opts), default=0)

    lt = str(layout_type or "")
    if lt == "1":
        per_line = 1
    elif lt == "2":
        per_line = 2
    elif lt == "4":
        per_line = 4
    elif has_img or max_len > 35:
        per_line = 1
    elif max_len > 12:
        per_line = 2
    else:
        per_line = 4

    def add_one(p, idx, host=None):
        label = p.add_run(chr(65 + idx))
        label.bold = True
        if opts[idx].get("is_correct") and show_answers:
            label.underline = True
            label.font.color.rgb = RGBColor(0xD3, 0x2F, 0x2F)
        punctuation = p.add_run(". ")
        punctuation.bold = True
        _write_option_body(p, opts[idx], figures, math_batch, host=host)

    if per_line == 1:
        # Mỗi phương án 1 đoạn riêng — an toàn để tách thêm đoạn nếu có
        # hard_break bên trong (host=doc).
        for i in range(len(opts)):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(DOCX_OPTION_LEFT_INDENT_CM)
            add_one(p, i, host=doc)
        return

    # 2/4 phương án CHUNG 1 đoạn, ngăn cách bằng tab stop — hard_break bên
    # trong 1 phương án ở đây KHÔNG tách đoạn được (sẽ phá layout cột theo
    # tab), nên KHÔNG truyền host, giữ `add_break()` cũ cho trường hợp hiếm
    # gặp này (phương án ngắn thường không có hard_break).
    tab_positions = tuple(Cm(pos) for pos in _option_tab_positions_cm(per_line))
    for start in range(0, len(opts), per_line):
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(DOCX_OPTION_LEFT_INDENT_CM)
        for pos in tab_positions:
            p.paragraph_format.tab_stops.add_tab_stop(pos)
        group = range(start, min(start + per_line, len(opts)))
        for j, idx in enumerate(group):
            if j > 0:
                p.add_run("\t")
            add_one(p, idx)


def _add_tf_options(doc, opts, figures, show_answers=False, math_batch=None):
    """a)/b)/c)/d) — luôn mỗi phương án một dòng (không gộp tab như mc)."""
    for i, o in enumerate(opts):
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.5)
        label = p.add_run(chr(97 + i))
        label.bold = True
        if o.get("is_correct") and show_answers:
            label.underline = True
            label.font.color.rgb = RGBColor(0xD3, 0x2F, 0x2F)
        punctuation = p.add_run(") ")
        punctuation.bold = True
        _write_option_body(p, o, figures, math_batch, host=doc)


def _has_solution_content(tree):
    """An image-only solution is renderable even when its text length is zero."""
    return content_len(tree) > 0 or has_image(tree) or has_minipage_height(tree)


def add_question(doc, rec, num, figures=None, show_answers=True, include_solution=True, math_batch=None):
    """Một câu -> các đoạn trong tài liệu Word.

    `include_solution=False` bỏ hẳn lời giải (đề sạch cho học sinh).
    `show_answers=False` (mà `include_solution=True`, vd trang lời giải cho
    giáo viên nhưng chưa muốn lộ đáp án) chỉ bỏ dòng "Chọn X"/tô đúng-sai,
    KHÔNG bỏ lời giải/giải thích — khớp pattern đã dùng ở `write/tex.py`.
    `math_batch` — xem `add_inline`.
    """
    qt = rec["question_type"]
    opts = rec.get("options") or []
    side_images = write_field(
        doc, rec["content_doc"], figures, lead=f"Câu {num}: ",
        math_batch=math_batch, defer_side_images=True,
    )

    # Ảnh từng được khai báo side:left/right: đặt ngay dưới nội dung hỏi và
    # trước các phương án A/B/C/D hoặc a/b/c/d.
    if side_images:
        add_blocks(doc, side_images, figures, math_batch)

    if qt == "mc":
        _add_mc_options(
            doc, opts,
            rec.get("word_option_layout") or rec.get("layout_type"),
            figures, show_answers, math_batch,
        )
    elif qt == "tf":
        _add_tf_options(doc, opts, figures, show_answers, math_batch)

    sol = rec.get("solution_doc") or {}

    def add_solution_heading():
        # "Lời giải" là đoạn RIÊNG, CĂN GIỮA, in đậm — khớp nguyên xi
        # `word_exporter.py` (`[CENTER]\textbf{Lời giải}`, LUÔN in ra khi
        # include_solution=True, kể cả khi bản thân nội dung lời giải rỗng,
        # vì luôn có "Chọn X"/"Trả lời ngắn"/giải thích Đúng-Sai theo sau).
        # KHÔNG dính liền vào đoạn nội dung như một "lead" — khác thiết kế
        # ban đầu, sửa lại cho đúng thị giác bản cũ.
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.add_run("Lời giải").bold = True

    if qt == "mc":
        if include_solution:
            add_solution_heading()
            if _has_solution_content(sol):
                write_field(doc, sol, figures, math_batch=math_batch)
            correct = next((o for o in opts if o["is_correct"]), None)
            if show_answers and correct is not None:
                label = chr(65 + opts.index(correct))
                doc.add_paragraph().add_run(f"Chọn {label}").bold = True
    elif qt == "tf":
        if include_solution:
            add_solution_heading()
            if _has_solution_content(sol):
                write_field(doc, sol, figures, math_batch=math_batch)
            for i, o in enumerate(opts):
                expl = o.get("explaination_doc") or {}
                # Answer keys still need each status when no explanation exists.
                if not show_answers and not _has_solution_content(expl):
                    continue
                status = "Đúng" if (show_answers and o["is_correct"]) else \
                    ("Sai" if show_answers else "")
                lead = f"{chr(97 + i)}) {status}. " if status else f"{chr(97 + i)}) "
                # Dựng toàn bộ TreeDoc: đoạn chữ đầu nối ngay sau nhãn;
                # bảng/ảnh/list/cột phía sau được add_blocks tạo đúng loại
                # phần tử thay vì bị bỏ qua như vòng lặp chỉ nhận paragraph.
                write_field(
                    doc, expl, figures, lead=lead, math_batch=math_batch,
                )
    elif qt == "sa":
        # Không có "phương án" để hiện trên đề sạch — chỉ hiện ở lời giải,
        # khớp `word_exporter.py:269-276` (câu trả lời ngắn không có gì để
        # in ngoài đề bài khi include_solution=False).
        if include_solution and opts:
            add_solution_heading()
            p = doc.add_paragraph()
            p.add_run("Trả lời ngắn: ").bold = True
            if show_answers:
                _write_option_body(p, opts[0], figures, math_batch, host=doc)
            if _has_solution_content(sol):
                write_field(doc, sol, figures, math_batch=math_batch)

def setup_document(doc):
    """Khổ trang/lề/font mặc định — đặt 1 LẦN lúc tạo tài liệu, thay vì dò
    lại từng đoạn sau khi dựng xong như bộ cũ (`word_exporter.py` phải làm
    vậy vì đi qua pandoc, không kiểm soát được lúc dựng). Khổ A4, lề khớp
    `scripts/create_ref.py` (reference.docx của bộ cũ) để hai bản ra cùng
    kích thước trang dù không dùng chung cơ chế reference-doc nào.
    """
    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.left_margin = Cm(1.5)
    section.right_margin = Cm(1.2)
    section.top_margin = Cm(1.15)
    section.bottom_margin = Cm(1.2)

    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)
    normal.paragraph_format.space_after = Pt(0)
    normal.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    return doc


def to_docx(recs, path, figures=None, title=None, show_answers=True, include_solution=True, render_math=True):
    """Danh sách câu -> file `.docx`. `render_math=True` gọi pandoc 1 lần
    cuối để thay công thức chữ nghiêng bằng OMML thật (`docx_math` điều phối
    sang `docx_math_omml`);
    `False` giữ nguyên chữ nghiêng (test nhanh không cần pandoc)."""
    doc = setup_document(Document())
    if title:
        doc.add_heading(title, level=1)
    math_batch = [] if render_math else None
    for i, rec in enumerate(recs, 1):
        add_question(doc, rec, i, figures, show_answers=show_answers, include_solution=include_solution, math_batch=math_batch)
    if render_math:
        from .docx_math import flush_math_batch
        flush_math_batch(doc, math_batch)
    from .docx_fonts import embed_document_fonts

    with io.BytesIO() as output:
        doc.save(output)
        docx_bytes = embed_document_fonts(output.getvalue())
    if hasattr(path, "write"):
        path.write(docx_bytes)
    else:
        with open(path, "wb") as target:
            target.write(docx_bytes)
    return path
