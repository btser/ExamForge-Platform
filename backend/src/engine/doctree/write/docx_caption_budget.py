"""Bounded plain-text caption estimates for flexible image/caption pairs.

This uses bundled Times New Roman advances, not a Word layout engine. A full
extra baseline is reserved for wrapping/rounding differences. Native Word QA
remains necessary; these estimates are never a verified-fit receipt.
"""
from dataclasses import dataclass
from functools import lru_cache
import math
import unicodedata

from docx.oxml.ns import qn
from docx.shape import InlineShape
from PIL import ImageFont

from ..read.tex_presentation import UnsupportedPresentation
from .docx_images import _baseline_points, minipage_image_height_limit
from .table_layout import FONT_DIR


@dataclass(frozen=True)
class CaptionEstimate:
    lines: int
    line_height_pt: float
    spacing_pt: float
    safety_lines: int
    content_width_twips: float
    reserve_pt: float


@dataclass(frozen=True)
class ImageCaptionBudget:
    caption: CaptionEstimate
    caption_flows: bool
    image_page_limit_emu: int
    caption_reserve_emu: int
    image_limit_emu: int
    image_before_emu: tuple[int, int]
    image_after_emu: tuple[int, int]


def _unsupported(detail):
    raise UnsupportedPresentation("Chưa tính được ngân sách chú thích Word: " + detail)


def _style_fonts(style):
    while style is not None:
        yield style.font
        style = style.base_style


def _run_fonts(run, paragraph):
    return [run.font, *_style_fonts(run.style), *_style_fonts(paragraph.style)]


def _default_run_properties(paragraph):
    defaults = paragraph.part.document.styles.element.find(qn("w:docDefaults"))
    node = defaults.find(qn("w:rPrDefault")) if defaults is not None else None
    return node.find(qn("w:rPr")) if node is not None else None


def _property(layers, name):
    for properties in layers:
        node = properties.find(qn("w:" + name))
        if node is not None:
            return node
    return None


def _on_off(node):
    if node is None:
        return False
    value = node.get(qn("w:val"), "1")
    if value not in ("1", "true", "on", "0", "false", "off"):
        _unsupported("thuộc tính bật/tắt không hợp lệ")
    return value in ("1", "true", "on")


def _toggle(run, paragraph, defaults, name):
    """Style toggle properties differ from absolute direct run formatting."""
    state = _on_off(defaults.find(qn("w:" + name))) if defaults is not None else False
    for style in (paragraph.style, run.style):
        for font in reversed(list(_style_fonts(style))):
            props = font._element.rPr
            if props is not None and _on_off(props.find(qn("w:" + name))):
                state = not state
    props = run._r.rPr
    direct = props.find(qn("w:" + name)) if props is not None else None
    return _on_off(direct) if direct is not None else state


def _font_slot(layers, slot):
    for properties in layers:
        names = properties.find(qn("w:rFonts"))
        if names is None:
            continue
        # A theme binding wins over the literal in the same effective layer.
        if names.get(qn("w:" + slot + "Theme")) is not None:
            _unsupported("font theme chưa được giải tường minh")
        value = names.get(qn("w:" + slot))
        if value is not None:
            return value
    return None


@lru_cache(maxsize=64)
def _strict_font(filename, points):
    path = FONT_DIR / filename
    try:
        from fontTools.ttLib import TTFont
        font = ImageFont.truetype(str(path), max(1, round(points * 8)))
        with TTFont(path, lazy=True) as parsed:
            coverage = frozenset(parsed.getBestCmap() or ())
    except (ImportError, OSError, ValueError) as exc:
        raise UnsupportedPresentation("Thiếu font Times New Roman đi kèm để đo chú thích") from exc
    return font, coverage


def _run_measurement(run, paragraph):
    fonts = _run_fonts(run, paragraph)
    defaults = _default_run_properties(paragraph)
    layers = [font._element.rPr for font in fonts if font._element.rPr is not None]
    if defaults is not None:
        layers.append(defaults)
    ascii_family, hansi_family = (_font_slot(layers, slot) for slot in ("ascii", "hAnsi"))
    if ascii_family is None or hansi_family is None:
        _unsupported("thiếu font ASCII/Unicode tường minh")
    if ascii_family != hansi_family:
        _unsupported("font ASCII và Unicode khác nhau")
    if ascii_family != "Times New Roman":
        _unsupported("font ngoài Times New Roman chưa được hỗ trợ")
    node = _property(layers, "sz")
    try:
        points = float(node.get(qn("w:val"))) / 2 if node is not None else None
    except (TypeError, ValueError):
        _unsupported("cỡ chữ không hợp lệ")
    if points is None or not math.isfinite(points) or points <= 0:
        _unsupported("thiếu cỡ chữ tường minh")
    for name in ("caps", "smallCaps", "vanish"):
        if _toggle(run, paragraph, defaults, name):
            _unsupported("kiểu chữ có biến đổi hình học chưa hỗ trợ")
    vertical = _property(layers, "vertAlign")
    if vertical is not None and vertical.get(qn("w:val"), "baseline") != "baseline":
        _unsupported("chỉ số trên/dưới chưa được hỗ trợ trong caption")
    if any(_on_off(_property(layers, name)) for name in ("rtl", "cs", "webHidden")):
        _unsupported("kiểu chữ RTL/complex-script/ẩn chưa hỗ trợ")
    for name, normal in (("spacing", "0"), ("position", "0"), ("w", "100")):
        node = _property(layers, name)
        if node is not None and node.get(qn("w:val"), normal) != normal:
            _unsupported("character spacing/position/scale chưa được hỗ trợ")
    if _property(layers, "fitText") is not None:
        _unsupported("fitText chưa được hỗ trợ")
    bold = _toggle(run, paragraph, defaults, "b")
    italic = _toggle(run, paragraph, defaults, "i")
    filename = "timesbi.ttf" if bold and italic else "timesbd.ttf" if bold else "timesi.ttf" if italic else "times.ttf"
    font, coverage = _strict_font(filename, points)
    ascent, descent = font.getmetrics()
    return font, coverage, (ascent + descent) / 8


def _caption_indents(paragraph, property_sources):
    values = {}
    for props in property_sources(paragraph):
        if props.find(qn("w:numPr")) is not None:
            _unsupported("numbering trong caption chưa hỗ trợ")
        bidi = props.find(qn("w:bidi"))
        if bidi is not None and bidi.get(qn("w:val"), "1") not in ("0", "false", "off"):
            _unsupported("caption RTL chưa hỗ trợ")
        node = props.find(qn("w:ind"))
        if node is None:
            continue
        if any(node.get(qn("w:" + key)) not in (None, "0") for key in
               ("leftChars", "rightChars", "startChars", "endChars", "firstLineChars", "hangingChars", "hanging")):
            _unsupported("thụt lề theo ký tự hoặc hanging chưa hỗ trợ")
        for key, logical in (("left", "start"), ("right", "end"), ("firstLine", "firstLine")):
            raw = node.get(qn("w:" + logical), node.get(qn("w:" + key)))
            if key not in values and raw is not None:
                try:
                    value = float(raw)
                except ValueError:
                    _unsupported("thụt lề không hợp lệ")
                if not math.isfinite(value) or value < 0:
                    _unsupported("thụt lề âm/không xác định chưa hỗ trợ")
                values[key] = value
    # Use the smaller first-line width for every line: intentionally conservative.
    return sum(values.get(key, 0) for key in ("left", "right", "firstLine"))


def _wrapped_lines(glyphs, width):
    lines, used, index = 1, 0.0, 0
    while index < len(glyphs):
        space = glyphs[index][0] == " "
        end = index + 1
        while end < len(glyphs) and (glyphs[end][0] == " ") == space:
            end += 1
        token = glyphs[index:end]
        wanted = sum(value for _, value in token)
        if space:
            # Trailing spaces need not consume a new line.
            used = min(width, used + wanted)
        elif wanted <= width:
            if used and used + wanted > width:
                lines += 1
                used = 0.0
            used += wanted
        else:
            # Do not depend on Word filling the previous line with fragments
            # of an over-wide token. Starting it on a fresh line reserves more
            # room while still measuring the token by actual glyph advances.
            if used:
                lines += 1
                used = 0.0
            for _, advance in token:
                if advance > width:
                    _unsupported("một ký tự rộng hơn vùng caption")
                if used and used + advance > width:
                    lines += 1
                    used = 0.0
                used += advance
        index = end
    return lines


def estimate_caption(paragraph, cell_width_twips, space_points, property_sources):
    """Estimate bounded plain-text wrapping, with no native-fit assertion."""
    width = float(cell_width_twips) - _caption_indents(paragraph, property_sources)
    if not math.isfinite(width) or width <= 0:
        _unsupported("không còn độ rộng caption")
    if any(child.tag not in (qn("w:pPr"), qn("w:r")) for child in paragraph._p):
        _unsupported("caption có cấu trúc ngoài text thuần")
    glyphs, font_height = [], 0.0
    for run in paragraph.runs:
        if any(child.tag not in (qn("w:rPr"), qn("w:t")) for child in run._r):
            _unsupported("caption có tab/ngắt dòng hoặc đối tượng chưa hỗ trợ")
        if not run.text:
            continue
        font, coverage, height = _run_measurement(run, paragraph)
        font_height = max(font_height, height)
        for char in run.text:
            if (unicodedata.category(char).startswith("C") or char in "\u2028\u2029"
                    or unicodedata.bidirectional(char) in ("R", "AL", "AN")):
                _unsupported("caption có ký tự điều khiển/RTL chưa hỗ trợ")
            if ord(char) not in coverage:
                _unsupported("ký tự không có trong font đi kèm")
            advance = font.getlength(char) * 20 / 8
            if not math.isfinite(advance) or advance < 0:
                _unsupported("font không cung cấp số đo hợp lệ")
            glyphs.append((char, advance))
    if not glyphs:
        _unsupported("caption rỗng")
    line_height = max(font_height, _baseline_points(paragraph, property_sources))
    spacing = sum(max(0.0, space_points(paragraph, name)) for name in ("space_before", "space_after"))
    lines = _wrapped_lines(glyphs, width)
    safety_lines = 1
    reserve = spacing + (lines + safety_lines) * line_height
    return CaptionEstimate(lines, line_height, spacing, safety_lines, width, reserve)


def fit_image_caption_pair(image_paragraph, caption_paragraph, cell):
    """Shrink one image to reserve estimated caption space; preserve all text.

    Long captions flow instead of being forced into one page. In that case
    reserve their initial two lines plus the same safety baseline. This fallback
    also requires native QA, especially for a tall image plus a long caption.
    """
    from .docx import _host_width_twips, _paragraph_property_sources, _paragraph_space_points

    caption = estimate_caption(caption_paragraph, _host_width_twips(cell),
                               _paragraph_space_points, _paragraph_property_sources)
    image_page_limit = minipage_image_height_limit(
        image_paragraph, _paragraph_space_points, _paragraph_property_sources)
    full_reserve = math.ceil(caption.reserve_pt * 12700)
    caption_flows = full_reserve >= image_page_limit
    reserve = (math.ceil((caption.spacing_pt + (2 + caption.safety_lines) * caption.line_height_pt) * 12700)
               if caption_flows else full_reserve)
    limit = image_page_limit - reserve
    if limit <= 0:
        _unsupported("khoảng cách caption không còn chỗ để đặt ảnh")
    inline = image_paragraph._p.find(".//" + qn("wp:inline"))
    if inline is None:
        _unsupported("thiếu ảnh inline của cặp")
    shape = InlineShape(inline)
    before = (shape.width, shape.height)
    if before[0] <= 0 or before[1] <= 0:
        _unsupported("kích thước ảnh không hợp lệ")
    if shape.height > limit:
        scale = limit / shape.height
        width, height = math.floor(shape.width * scale), math.floor(shape.height * scale)
        if min(width, height) <= 0:
            _unsupported("ảnh sau giới hạn quá nhỏ để biểu diễn")
        shape.width, shape.height = width, height
    return ImageCaptionBudget(caption, caption_flows, image_page_limit, reserve, limit,
                              before, (shape.width, shape.height))
