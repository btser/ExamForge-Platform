"""Post-MathType table reflow regressions using synthetic OOXML only.

No native Word/MathType process is launched. The fake OLE shapes carry explicit
point dimensions matching the geometry emitted by the worker.
"""
from __future__ import annotations

import io
import zipfile
import unittest
from unittest.mock import patch

from docx import Document
from docx.shared import Cm, Pt
from lxml import etree

from doctree.read.tex import read_field
from doctree.write.docx import add_blocks
from doctree.write import table_reflow
from doctree.write.docx_math import finalize_math_document


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
V = "urn:schemas-microsoft-com:vml"
O = "urn:schemas-microsoft-com:office:office"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
OLE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/oleObject"
OLE_BYTES = b"synthetic-ole-payload-preserve-me"


def _qn(ns: str, local: str) -> str:
    return f"{{{ns}}}{local}"


def _table_node(*, fixed=False, nested=False):
    """A merged 2-column header with enough room available to grow naturally."""
    header = {
        "colspan": 2,
        "align": "c",
        # MathType replaces the source math node between these text fragments.
        "content": [
            {"type": "text", "text": "Nhiệt độ lúc đầu ("},
            {"type": "text", "text": ")"},
        ],
    }
    rows = [
        [{"content": [{"type": "text", "text": "Bước"}]}, header],
        [
            {"content": [{"type": "text", "text": "Bước 1"}]},
            {"content": [{"type": "text", "text": "22,5"}]},
            {"content": [{"type": "text", "text": "22,5"}]},
        ],
    ]
    if nested:
        inner = {
            "type": "table",
            "align": ["l", "c"],
            "rows": [[
                {"content": [{"type": "text", "text": "Nested result header"}]},
                {"content": [{"type": "text", "text": "Value"}]},
            ], [
                {"content": [{"type": "text", "text": "Bước 1"}]},
                {"content": [{"type": "text", "text": "22,5"}]},
            ]],
        }
        rows[1][1]["content"] = [inner]
    node = {"type": "table", "align": ["l", "c", "c"], "rows": rows}
    if fixed:
        node["column_widths"] = ["2cm", "2cm", "2cm"]
    return node


def _document(node):
    doc = Document()
    section = doc.sections[0]
    section.page_width = Cm(21)
    section.left_margin = Cm(1.5)
    section.right_margin = Cm(1.5)
    doc.styles["Normal"].font.name = "Times New Roman"
    doc.styles["Normal"].font.size = Pt(12)
    add_blocks(doc, [node], {})
    return doc


def _put_fake_ole(docx_bytes: bytes, *, table_index=0, row_index=0, cell_index=1,
                  width="13pt", height="10pt", with_geometry=True,
                  ole_nested=False) -> bytes:
    """Add a tiny synthetic embedded equation and preserve a binary OLE part."""
    source = io.BytesIO(docx_bytes)
    with zipfile.ZipFile(source, "r") as zin:
        entries = {name: zin.read(name) for name in zin.namelist()}

    root = etree.fromstring(entries["word/document.xml"])
    tables = root.findall(f".//{_qn(W, 'tbl')}")
    cell = tables[table_index].findall(f"./{_qn(W, 'tr')}")[row_index].findall(
        f"./{_qn(W, 'tc')}"
    )[cell_index]
    paragraph = cell.find(_qn(W, "p"))
    run = etree.Element(_qn(W, "r"))
    obj = etree.SubElement(run, _qn(W, "object"))
    shape_attrs = {}
    if with_geometry:
        shape_attrs["style"] = f"width:{width};height:{height}"
    shape = etree.SubElement(obj, _qn(V, "shape"), shape_attrs)
    # Match the current Java worker: OLEObject and VML shape are sibling
    # children of w:object. Geometry readers also accept OLE nested in shape.
    ole_parent = shape if ole_nested else obj
    etree.SubElement(ole_parent, _qn(O, "OLEObject"), {
        "Type": "Embed", "ProgID": "Equation.DSMT4", "ShapeID": "_x0000_i1025",
        "DrawAspect": "Content", "ObjectID": "_123456789", _qn(R, "id"): "rIdOleTest",
    })
    closing = next((item for item in paragraph.findall(_qn(W, "r"))
                    if "".join(item.itertext()).strip() == ")"), None)
    if closing is None:
        paragraph.append(run)
    else:
        paragraph.insert(paragraph.index(closing), run)
    entries["word/document.xml"] = etree.tostring(root, xml_declaration=True,
        encoding="UTF-8", standalone=True)

    rels = etree.fromstring(entries["word/_rels/document.xml.rels"])
    etree.SubElement(rels, _qn(REL, "Relationship"), {
        "Id": "rIdOleTest", "Type": OLE_REL, "Target": "embeddings/oleObject1.bin",
    })
    entries["word/_rels/document.xml.rels"] = etree.tostring(rels, xml_declaration=True,
        encoding="UTF-8", standalone=True)
    entries["word/embeddings/oleObject1.bin"] = OLE_BYTES

    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, payload in entries.items():
            zout.writestr(name, payload)
    return output.getvalue()


def _set_table_grid(docx_bytes, table_index, widths):
    """Set a measured pre-conversion baseline while keeping XML internally valid."""
    entries = _package_entries(docx_bytes)
    root = etree.fromstring(entries["word/document.xml"])
    table = root.findall(f".//{_qn(W, 'tbl')}")[table_index]
    grid = table.find(_qn(W, "tblGrid"))
    for column, width in zip(grid.findall(_qn(W, "gridCol")), widths):
        column.set(_qn(W, "w"), str(width))
    table_props = table.find(_qn(W, "tblPr"))
    table_width = table_props.find(_qn(W, "tblW"))
    table_width.set(_qn(W, "type"), "dxa")
    table_width.set(_qn(W, "w"), str(sum(widths)))
    for row in table.findall(_qn(W, "tr")):
        cursor = 0
        for cell in row.findall(_qn(W, "tc")):
            span = _span(cell)
            cell_width = cell.find(f"{_qn(W, 'tcPr')}/{_qn(W, 'tcW')}")
            cell_width.set(_qn(W, "type"), "dxa")
            cell_width.set(_qn(W, "w"), str(sum(widths[cursor:cursor + span])))
            cursor += span
    entries["word/document.xml"] = etree.tostring(root, xml_declaration=True,
        encoding="UTF-8", standalone=True)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in entries.items():
            archive.writestr(name, payload)
    return output.getvalue()


def _package_entries(docx_bytes):
    with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _document_root(docx_bytes):
    return etree.fromstring(_package_entries(docx_bytes)["word/document.xml"])


def _tables(docx_bytes):
    return _document_root(docx_bytes).findall(f".//{_qn(W, 'tbl')}")


def _grid_widths(table):
    grid = table.find(_qn(W, "tblGrid"))
    return [int(column.get(_qn(W, "w"))) for column in grid.findall(_qn(W, "gridCol"))]


def _span(cell):
    props = cell.find(_qn(W, "tcPr"))
    node = props.find(_qn(W, "gridSpan")) if props is not None else None
    return int(node.get(_qn(W, "val"))) if node is not None else 1


def _width_twips(element):
    props = element.find(_qn(W, "tcPr"))
    width = props.find(_qn(W, "tcW")) if props is not None else None
    return int(width.get(_qn(W, "w"))) if width is not None else None


def _effective_padding(cell, table):
    props = cell.find(_qn(W, "tcPr"))
    margins = props.find(_qn(W, "tcMar")) if props is not None else None
    if margins is None:
        table_props = table.find(_qn(W, "tblPr"))
        margins = table_props.find(_qn(W, "tblCellMar")) if table_props is not None else None
    if margins is None:
        return 216  # Word default left+right padding, in twips.
    values = []
    for side in ("start", "end"):
        item = margins.find(_qn(W, side))
        if item is None:
            item = margins.find(_qn(W, "left" if side == "start" else "right"))
        values.append(int(item.get(_qn(W, "w"))) if item is not None else 108)
    return sum(values)


def _check_grid_matches_cells(testcase, table):
    grid = _grid_widths(table)
    tbl_pr = table.find(_qn(W, "tblPr"))
    tbl_w = tbl_pr.find(_qn(W, "tblW")) if tbl_pr is not None else None
    testcase.assertEqual(tbl_w.get(_qn(W, "type")), "dxa")
    testcase.assertEqual(int(tbl_w.get(_qn(W, "w"))), sum(grid))
    for row in table.findall(_qn(W, "tr")):
        cursor = 0
        for cell in row.findall(_qn(W, "tc")):
            span = _span(cell)
            testcase.assertEqual(_width_twips(cell), sum(grid[cursor:cursor + span]))
            cursor += span


class TableOleReflowTests(unittest.TestCase):
    def _plan_and_bytes(self, node=None, *, ole=True, **ole_options):
        doc = _document(node or _table_node())
        plans = table_reflow.capture_table_layouts(doc)
        buffer = io.BytesIO()
        doc.save(buffer)
        raw = buffer.getvalue()
        if ole:
            raw = _put_fake_ole(raw, **ole_options)
        return plans, raw

    def test_realistic_13pt_ole_extends_merged_header_and_keeps_grid_consistent(self):
        plans, raw = self._plan_and_bytes()
        # Actual 003 had a 2270-twip two-column header, while the independent
        # native measurement was 2077.5 content + 216 padding = 2293.5 twips.
        # Preserve that pre-conversion baseline to prove OLE geometry triggers
        # a real postpass growth of at least 24 twips.
        raw = _set_table_grid(raw, 0, [933, 668, 669])
        before = _tables(raw)[0]
        before_grid = _grid_widths(before)
        before_span = sum(before_grid[1:3])
        result = table_reflow.reflow_docx_tables(raw, plans)
        table = _tables(result)[0]
        after_grid = _grid_widths(table)
        header = table.findall(_qn(W, "tr"))[0].findall(_qn(W, "tc"))[1]

        # Independent fixture measurement from the 003 native comparison:
        # 2077.5 twips for header text + the 13pt embedded OLE extent (260
        # twips) is represented by the known 2077.5 content total, plus 216
        # twips effective cell padding. This is deliberately not computed by
        # table_layout's estimator.
        actual_required = 2077.5 + 216
        self.assertGreaterEqual(sum(after_grid[1:3]), actual_required)
        self.assertGreaterEqual(_width_twips(header), actual_required)
        self.assertGreater(sum(after_grid[1:3]), before_span)
        self.assertEqual(after_grid[0], before_grid[0])
        _check_grid_matches_cells(self, table)

    def test_manual_and_explicit_source_widths_remain_authoritative(self):
        cases = (
            ({**_table_node(), "widths": [0.34, 0.33, 0.33]}, "manual"),
            (_table_node(fixed=True), "source"),
        )
        for node, kind in cases:
            plans, raw = self._plan_and_bytes(node)
            before = _grid_widths(_tables(raw)[0])
            result = table_reflow.reflow_docx_tables(raw, plans)
            after = _grid_widths(_tables(result)[0])
            self.assertEqual(after, before)
            self.assertLessEqual(sum(after), 10206)  # 18cm A4 text area in twips.
            if kind == "source":
                self.assertTrue(all(abs(width - (1134 + 216 + 10)) <= 3 for width in after))
            _check_grid_matches_cells(self, _tables(result)[0])

    def test_manual_columns_below_full_width_do_not_expand_after_ole_conversion(self):
        node = {"type": "columns", "columns": [
            {"width": 0.3, "content": [{"type": "paragraph", "content":[
                {"type": "text", "text": "Left"}]}]},
            {"width": 0.5, "content": [{"type": "paragraph", "content":[
                {"type": "text", "text": "Right"}]}]},
        ]}
        doc = Document()
        doc.sections[0].page_width = Cm(21)
        doc.sections[0].left_margin = Cm(1.5)
        doc.sections[0].right_margin = Cm(1.5)
        add_blocks(doc, [node], {})
        plans = table_reflow.capture_table_layouts(doc)
        buffer = io.BytesIO()
        doc.save(buffer)
        raw = _put_fake_ole(buffer.getvalue(), cell_index=0)
        before_widths = _grid_widths(_tables(raw)[0])
        self.assertLess(sum(before_widths), 10206)

        result = table_reflow.reflow_docx_tables(raw, plans)
        after_widths = _grid_widths(_tables(result)[0])
        self.assertLessEqual(abs(sum(after_widths) - sum(before_widths)), 1)
        self.assertAlmostEqual(after_widths[0] / sum(after_widths), 0.3 / 0.8, delta=0.01)
        self.assertAlmostEqual(after_widths[1] / sum(after_widths), 0.5 / 0.8, delta=0.01)
        _check_grid_matches_cells(self, _tables(result)[0])

    def test_minipage_declared_fraction_is_retained_after_reflow(self):
        source = (r"\begin{minipage}{0.3\linewidth}Left\end{minipage}"
                  r"\begin{minipage}{0.5\linewidth}Right\end{minipage}")
        tree, figures = read_field(source)
        widths = [column["width"] for column in tree["content"][0]["columns"]]
        self.assertEqual(widths, [0.3, 0.5])
        doc = Document()
        doc.sections[0].page_width = Cm(21)
        doc.sections[0].left_margin = Cm(1.5)
        doc.sections[0].right_margin = Cm(1.5)
        add_blocks(doc, tree["content"], figures.by_id())
        plans = table_reflow.capture_table_layouts(doc)
        buffer = io.BytesIO()
        doc.save(buffer)
        raw = _put_fake_ole(buffer.getvalue(), cell_index=0, width="80pt")
        before = _grid_widths(_tables(raw)[0])
        self.assertAlmostEqual(before[0] / sum(before), 0.3 / 0.8, delta=0.01)
        self.assertAlmostEqual(before[1] / sum(before), 0.5 / 0.8, delta=0.01)

        result = table_reflow.reflow_docx_tables(raw, plans)
        after = _grid_widths(_tables(result)[0])
        self.assertLessEqual(abs(sum(after) - sum(before)), 1)
        self.assertAlmostEqual(after[0] / sum(after), 0.3 / 0.8, delta=0.01)
        self.assertAlmostEqual(after[1] / sum(after), 0.5 / 0.8, delta=0.01)

    def test_rowspan_and_colspan_grid_widths_stay_consistent_after_growth(self):
        node = {"type": "table", "align": ["l", "c", "c"], "rows": [
            [
                {"rowspan": 2, "content": [{"type": "text", "text": "Step"}]},
                {"colspan": 2, "align": "c", "content":[
                    {"type": "text", "text": "Nhiệt độ lúc đầu ("},
                    {"type": "text", "text": ")"},
                ]},
            ],
            [
                {"content": [{"type": "text", "text": "22,5"}]},
                {"content": [{"type": "text", "text": "22,5"}]},
            ],
        ]}
        plans, raw = self._plan_and_bytes(node, ole=False)
        raw = _put_fake_ole(raw, width="13pt")
        raw = _set_table_grid(raw, 0, [933, 668, 669])
        result = table_reflow.reflow_docx_tables(raw, plans)
        table = _tables(result)[0]
        rows = table.findall(_qn(W, "tr"))
        self.assertEqual(_span(rows[0].findall(_qn(W, "tc"))[0]), 1)
        self.assertEqual(_span(rows[0].findall(_qn(W, "tc"))[1]), 2)
        self.assertEqual(rows[0].findall(_qn(W, "tc"))[0].find(
            f"{_qn(W, 'tcPr')}/{_qn(W, 'vMerge')}").get(_qn(W, "val")), "restart")
        _check_grid_matches_cells(self, table)

    def test_nested_automatic_tables_grow_within_the_parent_cell(self):
        plans, raw = self._plan_and_bytes(_table_node(nested=True), ole=False)
        raw = _put_fake_ole(raw, table_index=1, row_index=0, cell_index=0,
                            width="200pt", height="10pt")
        before_parent = sum(_grid_widths(_tables(raw)[0]))
        result = table_reflow.reflow_docx_tables(raw, plans)
        tables = _tables(result)
        self.assertEqual(len(tables), 2)
        parent, child = tables
        parent_grid = _grid_widths(parent)
        child_width = sum(_grid_widths(child))
        parent_cell = parent.findall(_qn(W, "tr"))[1].findall(_qn(W, "tc"))[1]
        available_inside_parent = _width_twips(parent_cell) - _effective_padding(parent_cell, parent)
        self.assertLessEqual(child_width, available_inside_parent)
        self.assertGreater(sum(parent_grid), before_parent)
        self.assertLessEqual(sum(parent_grid), 10206)
        _check_grid_matches_cells(self, parent)
        _check_grid_matches_cells(self, child)

    def test_oversized_ole_raises_instead_of_clipping_or_mutating_package(self):
        for node in (None, _table_node(fixed=True), {**_table_node(), "widths": [.34, .33, .33]}):
            with self.subTest(node=node):
                plans, raw = self._plan_and_bytes(node, width="500pt", height="10pt")
                before = _package_entries(raw)
                with self.assertRaisesRegex(
                    table_reflow.UnsupportedPresentation,
                    r"(?:Bảng cần.*vùng chứa|OLE vượt vùng chứa)",
                ):
                    table_reflow.reflow_docx_tables(raw, plans)
                # Failure returns no partial package and cannot mutate input.
                self.assertEqual(_package_entries(raw), before)
                self.assertEqual(before["word/embeddings/oleObject1.bin"], OLE_BYTES)

    def test_ole_object_nested_inside_vml_shape_is_measured_too(self):
        plans, raw = self._plan_and_bytes(ole=False)
        raw = _put_fake_ole(raw, width="100pt", ole_nested=True)
        before = _grid_widths(_tables(raw)[0])
        result = table_reflow.reflow_docx_tables(raw, plans)
        after = _grid_widths(_tables(result)[0])
        self.assertNotEqual(after, before)
        self.assertTrue(all(width > 0 for width in after))

    def test_no_ole_or_missing_geometry_is_safe_and_missing_geometry_does_not_shrink(self):
        plans, raw = self._plan_and_bytes(ole=False)
        self.assertEqual(table_reflow.reflow_docx_tables(raw, plans), raw)

        # OMML-only fallback documents have no OLE extents to measure.
        entries = _package_entries(raw)
        root = etree.fromstring(entries["word/document.xml"])
        math_ns = "http://schemas.openxmlformats.org/officeDocument/2006/math"
        math = etree.SubElement(root.find(f".//{_qn(W, 'tc')}/{_qn(W, 'p')}"),
                                _qn(math_ns, "oMath"))
        etree.SubElement(math, _qn(math_ns, "r"))
        entries["word/document.xml"] = etree.tostring(root, xml_declaration=True,
            encoding="UTF-8", standalone=True)
        with_omml = io.BytesIO()
        with zipfile.ZipFile(with_omml, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, payload in entries.items():
                archive.writestr(name, payload)
        self.assertEqual(table_reflow.reflow_docx_tables(with_omml.getvalue(), plans),
                         with_omml.getvalue())

        plans, raw = self._plan_and_bytes(with_geometry=False)
        before = _grid_widths(_tables(raw)[0])
        result = table_reflow.reflow_docx_tables(raw, plans)
        self.assertEqual(_grid_widths(_tables(result)[0]), before)
        self.assertTrue(all(width > 0 for width in _grid_widths(_tables(result)[0])))

    def test_structural_fingerprint_mismatch_skips_reflow_safely(self):
        plans, raw = self._plan_and_bytes()
        root = _document_root(raw)
        table = root.find(f".//{_qn(W, 'tbl')}")
        row = table.findall(_qn(W, "tr"))[-1]
        extra = etree.fromstring(etree.tostring(row))
        table.append(extra)
        entries = _package_entries(raw)
        entries["word/document.xml"] = etree.tostring(root, xml_declaration=True,
            encoding="UTF-8", standalone=True)
        changed = io.BytesIO()
        with zipfile.ZipFile(changed, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, payload in entries.items():
                archive.writestr(name, payload)
        raw = changed.getvalue()
        self.assertEqual(table_reflow.reflow_docx_tables(raw, plans), raw)

    def test_reflow_changes_only_document_xml_and_preserves_ole_and_formatting(self):
        plans, raw = self._plan_and_bytes()
        before = _package_entries(raw)
        result = table_reflow.reflow_docx_tables(raw, plans)
        after = _package_entries(result)
        self.assertEqual(set(before), set(after))
        for name in set(before) - {"word/document.xml"}:
            self.assertEqual(after[name], before[name], name)
        self.assertEqual(after["word/embeddings/oleObject1.bin"], OLE_BYTES)

        before_root, after_root = etree.fromstring(before["word/document.xml"]), etree.fromstring(after["word/document.xml"])
        self.assertEqual([etree.tostring(e) for e in before_root.iter(_qn(W, "jc"))],
                         [etree.tostring(e) for e in after_root.iter(_qn(W, "jc"))])
        self.assertEqual([etree.tostring(e) for e in before_root.iter(_qn(W, "tblBorders"))],
                         [etree.tostring(e) for e in after_root.iter(_qn(W, "tblBorders"))])
        old_shape = next(before_root.iter(_qn(V, "shape")))
        new_shape = next(after_root.iter(_qn(V, "shape")))
        self.assertEqual(new_shape.get("style"), old_shape.get("style"))

    def test_finalize_runs_reflow_once_after_mocked_math_type_conversion(self):
        doc = _document(_table_node())
        events = []

        def fake_convert(docx_bytes, formulas):
            events.append("convert")
            self.assertEqual(formulas, ["x"])
            return _put_fake_ole(docx_bytes)

        real_reflow = table_reflow.reflow_docx_tables

        def record_reflow(docx_bytes, plans, logger=None):
            events.append("reflow")
            self.assertEqual(len(plans), 1)
            self.assertTrue(any(_qn(V, "shape") in e.tag for e in _document_root(docx_bytes).iter()))
            return real_reflow(docx_bytes, plans, logger=logger)

        with patch("doctree.write.docx_math.flush_omml_math_batch"), \
             patch("doctree.write.docx_math_mathtype.convert_docx_formulas", side_effect=fake_convert), \
             patch.object(table_reflow, "reflow_docx_tables", side_effect=record_reflow):
            output = finalize_math_document(doc, [("inline", None, "x")], "mathtype")
        self.assertEqual(events, ["convert", "reflow"])
        self.assertGreaterEqual(sum(_grid_widths(_tables(output)[0])), 0)


if __name__ == "__main__":
    unittest.main()
