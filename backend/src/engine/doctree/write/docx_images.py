"""Conservative page bounds for images inside flexible source minipages.

This limits an individual image, not the height of its containing text flow.
It is deliberately not a Word layout measurement or a fit guarantee.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import math

from docx.oxml.ns import qn

from ..read.tex_presentation import UnsupportedPresentation

_ACTIVE = ContextVar("flexible_minipage_images", default=False)


@contextmanager
def minipage_image_scope(enabled=True):
    token = _ACTIVE.set(_ACTIVE.get() or enabled)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def minipage_images_active():
    return _ACTIVE.get()


def _positive_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise UnsupportedPresentation("Kích thước Word không hợp lệ khi giới hạn ảnh") from exc
    if not math.isfinite(number) or number < 0:
        raise UnsupportedPresentation("Kích thước Word không hợp lệ khi giới hạn ảnh")
    return number


def _has_vertical_cell_geometry(element):
    if element is None:
        return False
    for node in element.iter():
        if node.tag in (qn("w:tcMar"), qn("w:tblCellMar")):
            if any(node.find(qn("w:" + edge)) is not None for edge in ("top", "bottom")):
                return True
        elif node.tag in (qn("w:tcBorders"), qn("w:tblBorders")):
            if any(node.find(qn("w:" + edge)) is not None for edge in ("top", "bottom", "insideH")):
                return True
    return False


def _style_chain(table, document):
    styles = {style.style_id: style.element for style in document.styles}
    properties = table.find(qn("w:tblPr"))
    style = properties.find(qn("w:tblStyle")) if properties is not None else None
    current = style.get(qn("w:val")) if style is not None else None
    if current is None:
        current = next((key for key, value in styles.items()
                        if value.get(qn("w:type")) == "table"
                        and value.get(qn("w:default"), "0") in ("1", "true", "on")), None)
    seen = set()
    while current and current not in seen:
        seen.add(current)
        element = styles.get(current)
        if element is None:
            break
        if (_has_vertical_cell_geometry(element.find(qn("w:tcPr")))
                or any(_has_vertical_cell_geometry(conditional)
                       for conditional in element.findall(qn("w:tblStylePr")))):
            raise UnsupportedPresentation(
                "Style ô bảng có lề hoặc viền dọc chưa giải được khi giới hạn ảnh minipage"
            )
        yield element.find(qn("w:tblPr"))
        base = element.find(qn("w:basedOn"))
        current = base.get(qn("w:val")) if base is not None else None


def _cell_overhead_twips(cell, document):
    row = cell.getparent()
    table = row.getparent()
    direct = cell.find(qn("w:tcPr"))
    properties = [table.find(qn("w:tblPr")), *_style_chain(table, document)]
    margin_sources = [direct.find(qn("w:tcMar")) if direct is not None else None]
    margin_sources += [value.find(qn("w:tblCellMar")) for value in properties if value is not None]
    border_sources = [direct.find(qn("w:tcBorders")) if direct is not None else None]
    border_sources += [value.find(qn("w:tblBorders")) for value in properties if value is not None]
    total = 0.0
    rows = table.findall(qn("w:tr"))
    for edge, outer in (("top", bool(rows) and row is rows[0]),
                        ("bottom", bool(rows) and row is rows[-1])):
        for source in margin_sources:
            margin = source.find(qn("w:" + edge)) if source is not None else None
            if margin is not None:
                unit = margin.get(qn("w:type"), "dxa")
                if unit not in ("dxa", "nil"):
                    raise UnsupportedPresentation("Lề dọc ô bảng chưa có đơn vị twip để giới hạn ảnh")
                total += 0 if unit == "nil" else _positive_number(margin.get(qn("w:w"), "0"))
                break
        # Direct cell borders are physical edges; table/style interior edges
        # use insideH. Only their inward halves consume cell content space.
        for index, source in enumerate(border_sources):
            name = edge if index == 0 or outer else "insideH"
            border = source.find(qn("w:" + name)) if source is not None else None
            if border is not None:
                if border.get(qn("w:val"), "none") not in ("none", "nil"):
                    total += _positive_number(border.get(qn("w:sz"), "0")) * 1.25
                break
    return total


def _baseline_points(paragraph, property_sources):
    """Reserve one inherited font/line baseline, not an exact text ink box."""
    sizes = []
    style = paragraph.style
    while style is not None:
        if style.font.size is not None:
            sizes.append(style.font.size.pt)
            break
        style = style.base_style
    defaults = paragraph.part.document.styles.element.find(qn("w:docDefaults"))
    default_run = defaults.find(qn("w:rPrDefault")) if defaults is not None else None
    default_properties = default_run.find(qn("w:rPr")) if default_run is not None else None
    default_size = default_properties.find(qn("w:sz")) if default_properties is not None else None
    if not sizes and default_size is not None:
        sizes.append(_positive_number(default_size.get(qn("w:val"))) / 2)
    for run in paragraph.runs:
        if run.font.size is not None:
            sizes.append(run.font.size.pt)
        run_style = run.style
        if run_style is not None and run_style.font.size is not None:
            sizes.append(run_style.font.size.pt)
    base = max(sizes or [12.0])
    sources = property_sources(paragraph)
    def inherited(name, fallback):
        for properties in sources:
            spacing = properties.find(qn("w:spacing"))
            if spacing is not None and spacing.get(qn("w:" + name)) is not None:
                return spacing.get(qn("w:" + name))
        return fallback
    line = _positive_number(inherited("line", "240"))
    rule = inherited("lineRule", "auto")
    if rule == "exact":
        raise UnsupportedPresentation(
            "Ảnh minipage trong đoạn có chiều cao dòng cố định có thể bị cắt; chưa hỗ trợ"
        )
    if rule not in ("auto", "atLeast"):
        raise UnsupportedPresentation("Khoảng cách dòng chưa được hỗ trợ khi giới hạn ảnh")
    return max(base, base * line / 240 if rule == "auto" else line / 20)


def minipage_image_height_limit(paragraph, space_points, property_sources):
    """EMU budget using the smallest usable section, not remaining page space."""
    document = paragraph.part.document
    heights = []
    for section in document.sections:
        if any(value is None for value in (section.page_height, section.top_margin, section.bottom_margin)):
            raise UnsupportedPresentation("Thiếu kích thước trang để giới hạn ảnh minipage")
        heights.append((section.page_height - section.top_margin - section.bottom_margin) / 635)
    if not heights:
        raise UnsupportedPresentation("Không có vùng trang để giới hạn ảnh minipage")
    reserved = sum(max(0.0, space_points(paragraph, name)) for name in ("space_before", "space_after")) * 20
    reserved += _baseline_points(paragraph, property_sources) * 20
    for ancestor in paragraph._p.iterancestors(qn("w:tc")):
        reserved += _cell_overhead_twips(ancestor, document)
    available = min(heights) - reserved
    if not math.isfinite(available) or available <= 0:
        raise UnsupportedPresentation("Lề ô và khoảng cách đoạn không còn chiều cao để đặt ảnh minipage")
    return max(1, math.floor(available * 635))
