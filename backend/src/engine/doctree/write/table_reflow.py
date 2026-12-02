"""Correct registered table widths after MathType supplies real OLE geometry.

Plans are runtime-only. The ZIP postpass changes only document.xml widths;
it never round-trips embedded objects through python-docx or calls a renderer.
"""
from __future__ import annotations

from copy import deepcopy
import io
import logging
import math
import re
import zipfile

from lxml import etree
from docx.oxml.ns import qn

from ..schema import TEX_DIMENSION_RE
from ..read.tex_presentation import UnsupportedPresentation
from .table_layout import text_width, allocate_column_widths

LOG = logging.getLogger(__name__)
NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
      "v": "urn:schemas-microsoft-com:vml",
      "o": "urn:schemas-microsoft-com:office:office",
      "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"}
REGISTRY = "_examforge_table_layouts"


def register_table_layout(host, table, node, available, page_width, overheads=None):
    normal = host.part.document.styles["Normal"].font
    registry = getattr(host.part, REGISTRY, None)
    if registry is None:
        registry = []
        setattr(host.part, REGISTRY, registry)
    registry.append((table._tbl, {
        "available": int(available), "page_width": int(page_width),
        "widths": deepcopy(node.get("widths")),
        "column_widths": deepcopy(node.get("column_widths")),
        "column_overheads": deepcopy(overheads),
        "width_fraction": float(node.get("_width_fraction", 1)),
        "points": normal.size.pt if normal.size else 12,
        "font": normal.name or "Times New Roman",
        "marks": [name for name, enabled in (("bold", normal.bold), ("italic", normal.italic)) if enabled],
    }))


def _fingerprint(table):
    # Formula replacement changes runs, never the table/cell topology.
    return tuple(tuple((_value(cell.find("w:tcPr/w:gridSpan", NS), "val", "1"),
                        _value(cell.find("w:tcPr/w:vMerge", NS), "val", "continue")
                        if cell.find("w:tcPr/w:vMerge", NS) is not None else None,
                        tuple(_fingerprint(child) for child in cell.findall("w:tbl", NS)))
                       for cell in row.findall("w:tc", NS))
                 for row in table.findall("w:tr", NS))


def capture_table_layouts(doc):
    tables = list(doc.element.iter(qn("w:tbl")))
    indices = {table: index for index, table in enumerate(tables)}
    return [{**deepcopy(plan), "index": indices[table], "table_count": len(tables),
             "fingerprint": _fingerprint(table)}
            for table, plan in getattr(doc.part, REGISTRY, []) if table in indices]


collect_table_layouts = capture_table_layouts


def _value(element, attr, default=None):
    return element.get(qn("w:" + attr), default) if element is not None else default


def _number(value, fallback=0):
    try:
        result = float(value)
        return result if math.isfinite(result) else fallback
    except (ValueError, TypeError):
        return fallback


def _grid(table):
    return [max(1, _number(col.get(qn("w:w")), 1))
            for col in table.findall("w:tblGrid/w:gridCol", NS)]


def _cells(table):
    for row in table.findall("w:tr", NS):
        start = int(_value(row.find("w:trPr/w:gridBefore", NS), "val", 0))
        for cell in row.findall("w:tc", NS):
            span = int(_value(cell.find("w:tcPr/w:gridSpan", NS), "val", 1))
            yield cell, start, span
            start += span


def _margins(cell, table, styles):
    sources = [cell.find("w:tcPr/w:tcMar", NS), table.find("w:tblPr/w:tblCellMar", NS)]
    style_id = _value(table.find("w:tblPr/w:tblStyle", NS), "val")
    seen = set()
    while style_id and style_id not in seen:
        seen.add(style_id)
        style = styles.get(style_id)
        if style is None:
            break
        sources.append(style.find("w:tblPr/w:tblCellMar", NS))
        style_id = _value(style.find("w:basedOn", NS), "val")
    result = []
    for logical, physical in (("start", "left"), ("end", "right")):
        width = 108
        for source in sources:
            if source is None:
                continue
            element = source.find("w:" + logical, NS)
            if element is None:
                element = source.find("w:" + physical, NS)
            if element is not None:
                width = max(0, _number(_value(element, "w")))
                break
        result.append(width)
    return sum(result)


def cell_horizontal_border_inset(cell, table, styles):
    """Inward half of each cell-edge stroke, in twips.

    Grid widths are measured between shared border centrelines. The supported
    Table Grid style uses a 4-eighth-point stroke, hence 10 twips in total for
    both inward halves. A borderless table has no such allowance.
    """
    count = len(table.findall("w:tblGrid/w:gridCol", NS))
    start, span = next(((column, span) for candidate, column, span in _cells(table)
                        if candidate is cell), (0, count))
    direct = cell.find("w:tcPr/w:tcBorders", NS)
    sources = [table.find("w:tblPr/w:tblBorders", NS)]
    style_id = _value(table.find("w:tblPr/w:tblStyle", NS), "val")
    seen = set()
    while style_id and style_id not in seen:
        seen.add(style_id)
        style = styles.get(style_id)
        if style is None:
            break
        sources.append(style.find("w:tblPr/w:tblBorders", NS))
        style_id = _value(style.find("w:basedOn", NS), "val")
    total = 0.0
    for logical, physical, outer in (("start", "left", start == 0),
                                      ("end", "right", start + span >= count)):
        edge = None
        if direct is not None:
            edge = direct.find("w:" + logical, NS)
            if edge is None:
                edge = direct.find("w:" + physical, NS)
        if edge is None:
            for source in sources:
                if source is None:
                    continue
                if outer:
                    edge = source.find("w:" + logical, NS)
                    if edge is None:
                        edge = source.find("w:" + physical, NS)
                else:
                    edge = source.find("w:insideV", NS)
                if edge is not None:
                    break
        if edge is not None and _value(edge, "val", "single") not in ("nil", "none"):
            total += max(0, _number(_value(edge, "sz"), 4)) * 2.5 / 2
    return total


def _geometry(element):
    """One inline object's visible width, with no nested-shape double count."""
    if element.tag == qn("w:object"):
        for shape in element.findall(".//v:shape", NS):
            match = re.search(r"(?:^|;)\s*width\s*:\s*([\d.]+)\s*(pt|in|cm|mm)\s*(?:;|$)",
                              shape.get("style", ""), re.I)
            if match:
                value = _number(match[1]) * {"pt": 20, "in": 1440,
                    "cm": 1440 / 2.54, "mm": 1440 / 25.4}[match[2].lower()]
                if value > 0:
                    return value
        return max(0, _number(element.get(qn("w:dxaOrig")) or element.get("dxaOrig")))
    if element.tag == qn("w:drawing"):
        extent = element.find("wp:inline/wp:extent", NS)
        return max(0, _number(extent.get("cx")) / 635) if extent is not None else 0
    if element.tag == qn("w:pict"):
        # Legacy non-OLE inline pictures also use a VML shape.
        proxy = etree.Element(qn("w:object"))
        for child in element:
            proxy.append(deepcopy(child))
        return _geometry(proxy)
    return 0


def _paragraph_width(paragraph, plan, styles):
    base = {"points": plan["points"], "font": plan["font"], "marks": set(plan.get("marks", []))}

    def properties(state, props):
        state = {**state, "marks": set(state["marks"])}
        if props is None:
            return state
        size = props.find("w:sz", NS)
        if size is not None:
            state["points"] = _number(_value(size, "val"), state["points"] * 2) / 2
        font = props.find("w:rFonts", NS)
        if font is not None:
            state["font"] = _value(font, "ascii", _value(font, "hAnsi", state["font"]))
        for key, name in (("b", "bold"), ("i", "italic")):
            flag = props.find("w:" + key, NS)
            if flag is not None:
                if _value(flag, "val", "1") in ("0", "false", "off"):
                    state["marks"].discard(name)
                else:
                    state["marks"].add(name)
        vertical = props.find("w:vertAlign", NS)
        if vertical is not None:
            state["marks"].difference_update(("subscript", "superscript"))
            value = _value(vertical, "val")
            if value in ("subscript", "superscript"):
                state["marks"].add(value)
        return state

    def styled(state, style_id):
        chain, seen = [], set()
        while style_id and style_id not in seen:
            seen.add(style_id)
            style = styles.get(style_id)
            if style is None:
                break
            chain.append(style)
            style_id = _value(style.find("w:basedOn", NS), "val")
        for style in reversed(chain):
            state = properties(state, style.find("w:rPr", NS))
        return state

    base = styled(base, _value(paragraph.find("w:pPr/w:pStyle", NS), "val"))
    maximum, line = 0.0, 0.0
    for run in paragraph.iter(qn("w:r")):
        state = styled(base, _value(run.find("w:rPr/w:rStyle", NS), "val"))
        state = properties(state, run.find("w:rPr", NS))
        for item in run:
            if item.tag == qn("w:t"):
                line += text_width(item.text or "", state["points"], state["marks"], state["font"])
            elif item.tag in (qn("w:br"), qn("w:cr")):
                maximum, line = max(maximum, line), 0
            elif item.tag == qn("w:tab"):
                line += state["points"] * 20 * 2
            elif item.tag in (qn("w:object"), qn("w:drawing"), qn("w:pict")):
                line += _geometry(item)
    return max(maximum, line)


def _declared(value, available, page_width):
    match = TEX_DIMENSION_RE.fullmatch(value.strip())
    if match is None:
        raise ValueError("unsupported table dimension")
    if match.group("absolute"):
        return float(match.group("absolute")) * {"cm": 1440 / 2.54, "mm": 1440 / 25.4,
            "in": 1440, "pt": 1440 / 72.27, "bp": 20}[match.group("unit")]
    reference = available if match.group("reference") == "linewidth" else page_width
    return float(match.group("relative") or 1) * reference


def _set_widths(table, widths):
    for column, width in zip(table.findall("w:tblGrid/w:gridCol", NS), widths):
        column.set(qn("w:w"), str(width))
    props = table.find("w:tblPr", NS)
    width = props.find("w:tblW", NS)
    if width is None:
        width = etree.SubElement(props, qn("w:tblW"))
    width.set(qn("w:type"), "dxa")
    width.set(qn("w:w"), str(sum(widths)))
    for cell, col, span in _cells(table):
        props = cell.find("w:tcPr", NS)
        if props is None:
            props = etree.Element(qn("w:tcPr"))
            cell.insert(0, props)
        width = props.find("w:tcW", NS)
        if width is None:
            width = etree.SubElement(props, qn("w:tcW"))
        width.set(qn("w:type"), "dxa")
        width.set(qn("w:w"), str(sum(widths[col:col + span])))


def reflow_docx_tables(docx_bytes, plans, logger=None):
    """Grow automatic table columns for rendered inline objects, bounded by host."""
    if not plans:
        return docx_bytes
    log = logger or LOG
    try:
        with zipfile.ZipFile(io.BytesIO(docx_bytes)) as archive:
            original = archive.read("word/document.xml")
            root = etree.fromstring(original, etree.XMLParser(resolve_entities=False, no_network=True))
            if not root.findall(".//w:object//o:OLEObject", NS):
                return docx_bytes
            tables = list(root.iter(qn("w:tbl")))
            if any(plan["table_count"] != len(tables) or plan["index"] >= len(tables)
                   or _fingerprint(tables[plan["index"]]) != plan["fingerprint"] for plan in plans):
                log.warning("Skipping table reflow: converted table structure differs from layout plans")
                return docx_bytes
            style_root = etree.fromstring(archive.read("word/styles.xml")) if "word/styles.xml" in archive.namelist() else None
            styles = {style.get(qn("w:styleId")): style for style in style_root} if style_root is not None else {}
            registered = {tables[plan["index"]]: plan for plan in plans}
            demands = {}
            # Reverse document order puts nested tables before their parents.
            for table in reversed(tables):
                baseline = _grid(table)
                if not baseline:
                    continue
                plan = registered.get(table)
                if plan is None:
                    demands[table] = baseline
                    continue
                count = len(baseline)
                manual = plan.get("widths") or []
                declared = plan.get("column_widths") or [None] * count
                if len(declared) != count:
                    raise ValueError("column count differs from layout plan")
                fixed = {i for i, value in enumerate(declared) if value}
                widths = list(baseline)
                if len(manual) == count and all(value > 0 for value in manual):
                    demands[table] = widths
                    continue
                for cell, col, span in sorted(_cells(table), key=lambda item: item[2]):
                    inner = max((_paragraph_width(p, plan, styles) for p in cell.findall("w:p", NS)), default=0)
                    inner = max(inner, max((sum(demands.get(child, _grid(child)))
                                           for child in cell.findall("w:tbl", NS)), default=0))
                    wanted = inner + _margins(cell, table, styles) + cell_horizontal_border_inset(cell, table, styles) + 2
                    indices = list(range(col, min(count, col + span)))
                    flexible = [i for i in indices if i not in fixed]
                    deficit = wanted - sum(widths[i] for i in indices)
                    if deficit > 0 and flexible:
                        for i in flexible:
                            widths[i] += deficit / len(flexible)
                demands[table] = widths
            # Parents receive their width first; children use the final inner cell.
            for table in tables:
                plan = registered.get(table)
                if plan is None:
                    continue
                available = plan["available"]
                parent_cell = table.getparent()
                if parent_cell.tag == qn("w:tc"):
                    parent_table = parent_cell.getparent().getparent()
                    cell_width = _number(_value(parent_cell.find("w:tcPr/w:tcW", NS), "w"), available)
                    available = cell_width - _margins(parent_cell, parent_table, styles) - cell_horizontal_border_inset(parent_cell, parent_table, styles)
                widths = list(demands[table])
                manual = plan.get("widths") or []
                fixed = {}
                if not manual:
                    overheads = list(plan.get("column_overheads") or [0.0] * len(widths))
                    for cell, col, span in _cells(table):
                        if span == 1:
                            overheads[col] = max(overheads[col], _margins(cell, table, styles)
                                + cell_horizontal_border_inset(cell, table, styles) + 2)
                    for i, value in enumerate(plan.get("column_widths") or []):
                        if value:
                            fixed[i] = _declared(value, available, plan["page_width"]) + overheads[i]
                resolved = allocate_column_widths(widths, available,
                    fixed_widths=fixed, manual=manual,
                    width_fraction=plan.get("width_fraction", 1))
                # Text may wrap in a fixed/manual column; an inline OLE object
                # cannot. Reject an impossible object rather than clip it.
                for cell, col, span in _cells(table):
                    content_box = sum(resolved[col:col + span]) - _margins(cell, table, styles) - cell_horizontal_border_inset(cell, table, styles)
                    objects = cell.xpath('./w:p//w:object | ./w:p//w:drawing | ./w:p//w:pict', namespaces=NS)
                    if any(_geometry(obj) > content_box + 1 for obj in objects):
                        raise UnsupportedPresentation("Công thức/hình OLE vượt vùng chứa của ô bảng")
                _set_widths(table, resolved)
            updated = etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)
            if updated == original:
                return docx_bytes
            output = io.BytesIO()
            with zipfile.ZipFile(output, "w") as result:
                result.comment = archive.comment
                for info in archive.infolist():
                    result.writestr(info, updated if info.filename == "word/document.xml" else archive.read(info))
            return output.getvalue()
    except UnsupportedPresentation:
        raise
    except (ValueError, KeyError, TypeError, IndexError, zipfile.BadZipFile, etree.XMLSyntaxError) as exc:
        log.warning("Skipping table reflow: %s", exc)
        return docx_bytes
