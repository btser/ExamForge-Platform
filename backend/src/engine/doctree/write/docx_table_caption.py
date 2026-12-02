"""Full-content-width Word wrapper for an explicit source table-caption pair."""
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.table import Table

from ..table_captions import validate_table_caption
from ..read.tex_presentation import UnsupportedPresentation
from .table_reflow import register_table_layout


def _flag(paragraph, name, enabled):
    getattr(paragraph.get_or_add_pPr(), "get_or_add_" + name)().set(
        qn("w:val"), "1" if enabled else "0")


def _flow(row):
    properties = row.get_or_add_trPr()
    node = OxmlElement("w:cantSplit")
    node.set(qn("w:val"), "0")
    properties.insert_element_before(node, "w:trHeight", "w:tblHeader", "w:tblCellSpacing",
                                     "w:jc", "w:hidden", "w:ins", "w:del", "w:trPrChange")


def _margins(name):
    node = OxmlElement(name)
    for edge in ("top", "left", "bottom", "right"):
        item = OxmlElement("w:" + edge)
        item.set(qn("w:w"), "0")
        item.set(qn("w:type"), "dxa")
        node.append(item)
    return node


def _borders(name):
    node = OxmlElement(name)
    edges = ["top", "left", "bottom", "right", "insideH", "insideV"]
    if name == "w:tcBorders":
        edges += ["tl2br", "tr2bl"]
    for edge in edges:
        item = OxmlElement("w:" + edge)
        item.set(qn("w:val"), "nil")
        node.append(item)
    return node


def _row(width):
    row = OxmlElement("w:tr")
    _flow(row)
    cell = OxmlElement("w:tc")
    properties = cell.get_or_add_tcPr()
    cell_width = properties.get_or_add_tcW()
    cell_width.set(qn("w:type"), "dxa")
    cell_width.set(qn("w:w"), str(width))
    properties.append(_borders("w:tcBorders"))
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:fill"), "auto")
    properties.append(shading)
    properties.append(_margins("w:tcMar"))
    align = OxmlElement("w:vAlign")
    align.set(qn("w:val"), "top")
    properties.append(align)
    row.append(cell)
    return row, cell


def _plain_paragraph(element, nonempty=False):
    if element.tag != qn("w:p"):
        return False
    if any(child.tag not in (qn("w:pPr"), qn("w:r")) for child in element):
        return False
    if any(child.tag not in (qn("w:rPr"), qn("w:t"))
           for run in element.findall(qn("w:r")) for child in run):
        return False
    value = "".join(item.text or "" for item in element.iter(qn("w:t"))).strip()
    return bool(value) if nonempty else not value


def wrap_table_caption(cell, column, available, page_width):
    """Wrap already-rendered content, keeping registered data-table elements alive.

    Registration with a single manual ratio fills the final parent content box
    again during OLE reflow; caption width never follows the data table's grid.
    """
    if not validate_table_caption(column):
        return
    blocks = [child for child in cell._tc if child.tag != qn("w:tcPr")]
    if sum(child.tag == qn("w:tbl") for child in blocks) != 1:
        raise UnsupportedPresentation("Cặp bảng–chú thích Word không có đúng một bảng dữ liệu")
    data = next(child for child in blocks if child.tag == qn("w:tbl"))
    captions = [child for child in blocks if _plain_paragraph(child, True)]
    if len(captions) != 1 or blocks.index(captions[0]) < blocks.index(data):
        raise UnsupportedPresentation("Không xác định được paragraph chú thích tường minh trong Word")
    caption = captions[0]
    # Column alignment is only the default; retain the caption's own setting.
    caption_alignment = column["content"][1].get("align")
    if caption_alignment is not None:
        jc_values = {"left": "left", "center": "center", "right": "right", "justify": "both"}
        if not isinstance(caption_alignment, str) or caption_alignment not in jc_values:
            raise UnsupportedPresentation("Căn lề chú thích bảng Word không được hỗ trợ")
        justification = caption.get_or_add_pPr().get_or_add_jc()
        justification.set(qn("w:val"), jc_values[caption_alignment])
    spacers = [child for child in blocks if child is not data and child is not caption]
    if any(not _plain_paragraph(child) for child in spacers):
        raise UnsupportedPresentation("Cặp bảng–chú thích có cấu trúc Word ngoài phạm vi hỗ trợ")
    width = int(available)
    if width <= 0:
        raise UnsupportedPresentation("Cặp bảng–chú thích không còn chiều rộng nội dung")
    wrapper = OxmlElement("w:tbl")
    properties = OxmlElement("w:tblPr")
    tbl_width = OxmlElement("w:tblW")
    tbl_width.set(qn("w:type"), "dxa")
    tbl_width.set(qn("w:w"), str(width))
    properties.append(tbl_width)
    for name, value in (("jc", "left"), ("tblCellSpacing", "0"), ("tblInd", "0")):
        node = OxmlElement("w:" + name)
        node.set(qn("w:val" if name == "jc" else "w:w"), value)
        if name != "jc":
            node.set(qn("w:type"), "dxa")
        properties.append(node)
    properties.append(_borders("w:tblBorders"))
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    properties.append(layout)
    properties.append(_margins("w:tblCellMar"))
    look = OxmlElement("w:tblLook")
    look.set(qn("w:val"), "0000")
    for key in ("firstRow", "lastRow", "firstColumn", "lastColumn"):
        look.set(qn("w:" + key), "0")
    for key in ("noHBand", "noVBand"):
        look.set(qn("w:" + key), "1")
    properties.append(look)
    wrapper.append(properties)
    grid = OxmlElement("w:tblGrid")
    col = OxmlElement("w:gridCol")
    col.set(qn("w:w"), str(width))
    grid.append(col)
    wrapper.append(grid)
    first, first_cell = _row(width)
    second, second_cell = _row(width)
    first_cell.append(data)
    for spacer in spacers:
        first_cell.append(spacer)
    if not spacers:
        first_cell.append(OxmlElement("w:p"))
    _flag(first_cell[-1], "keepNext", False)
    _flag(first_cell[-1], "keepLines", False)
    _flag(caption, "keepNext", False)
    _flag(caption, "keepLines", False)
    second_cell.append(caption)
    wrapper.append(first)
    wrapper.append(second)
    cell._tc.append(wrapper)
    cell._tc.append(OxmlElement("w:p"))
    register_table_layout(cell, Table(wrapper, cell), {"widths": [1]}, width, page_width)
