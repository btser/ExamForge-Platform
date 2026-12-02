"""Regression tests for source and rendered table column widths.

These tests inspect the parser's retained LaTeX dimensions and the actual
WordprocessingML table grid/cell widths. They do not launch Word, MathType,
TikZ, Pandoc, or a database.
"""
from __future__ import annotations

import base64
from copy import deepcopy
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Cm
from PIL import ImageFont

from doctree.read.tex import read_field
from exporters.pdf_html.preview import render_exam_preview_html
from exporters.pdf_html.renderer import _get_css
from doctree.write.docx import (
    DOCX_TEXT_WIDTH_CM,
    _source_width_twips,
    add_blocks,
)
from doctree.write.table_layout import intrinsic_columns
from doctree.write import table_reflow
from doctree.write.html import doc_to_html
from doctree.write.tex import block_tex


ROOT = Path(__file__).resolve().parents[5]
SOURCE_003 = ROOT / "test_latex" / "003.tex"


def _find_tables(node):
    if isinstance(node, dict):
        if node.get("type") == "table":
            yield node
        for value in node.values():
            yield from _find_tables(value)
    elif isinstance(node, list):
        for value in node:
            yield from _find_tables(value)


def _without_tex_spacing(value):
    if isinstance(value, dict):
        value.pop("tex_spacing", None)
        value.pop("spacing_after", None)
        for child in value.values():
            _without_tex_spacing(child)
    elif isinstance(value, list):
        for child in value:
            _without_tex_spacing(child)


def _all_text(node):
    if isinstance(node, dict):
        if node.get("type") == "text":
            yield node.get("text", "")
        for value in node.values():
            yield from _all_text(value)
    elif isinstance(node, list):
        for value in node:
            yield from _all_text(value)


def _balanced_environment(source: str, environment: str) -> str:
    token = re.compile(rf"\\(?P<action>begin|end)\{{{re.escape(environment)}\}}")
    matches = list(token.finditer(source))
    start = next(match for match in matches if match.group("action") == "begin")
    depth = 0
    for match in matches[matches.index(start):]:
        depth += 1 if match.group("action") == "begin" else -1
        if depth == 0:
            return source[start.start():match.end()]
    raise AssertionError(f"unterminated {environment}")


def _column_twips(table_element):
    grid = table_element.find(qn("w:tblGrid"))
    return [int(column.get(qn("w:w"))) for column in grid.findall(qn("w:gridCol"))]


def _cell_twips(cell_element):
    properties = cell_element.find(qn("w:tcPr"))
    width = properties.find(qn("w:tcW")) if properties is not None else None
    return int(width.get(qn("w:w"))) if width is not None else 0


def _table_property_sources(table, cell, property_name):
    cell_props = cell.find(qn("w:tcPr"))
    yield cell_props.find(qn(property_name)) if cell_props is not None else None
    table_props = table.find(qn("w:tblPr"))
    yield table_props.find(qn(property_name)) if table_props is not None else None
    # A table's style definition lives in styles.xml, outside this XML part;
    # these focused fixtures use Table Grid's documented defaults below.
    yield None


def _cell_horizontal_padding_twips(table, cell):
    for margins in _table_property_sources(table, cell, "w:tcMar"):
        if margins is None:
            continue
        values = []
        for edge in ("left", "right"):
            margin = margins.find(qn(f"w:{edge}"))
            if margin is not None:
                values.append(int(margin.get(qn("w:w"), "0")))
            else:
                values.append(108)
        return sum(values)
    # Table Grid inherits the 0.075in default from its style in this fixture.
    return 216


def _cell_border_budget_twips(table, cell):
    # Grid widths run between border centre lines: half of each edge is
    # inside the content box. Honour explicit borderless layout tables.
    sources = [cell.find("w:tcPr/w:tcBorders", namespaces={"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}),
               table.find("w:tblPr/w:tblBorders", namespaces={"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"})]
    for borders in sources:
        if borders is None:
            continue
        total = 0
        for edge in ("left", "right"):
            border = borders.find(qn(f"w:{edge}"))
            if border is not None and border.get(qn("w:val")) not in ("nil", "none"):
                total += int(border.get(qn("w:sz"), "4")) * 2.5 / 2
        return total
    return 10  # Two inward half-strokes of the default 0.5pt borders.


def _cell_content_box_twips(table, cell):
    return (_cell_twips(cell) - _cell_horizontal_padding_twips(table, cell)
            - _cell_border_budget_twips(table, cell))


def _twips(cm: float) -> int:
    return round(cm / 2.54 * 1440)


def _a4_document():
    document = Document()
    section = document.sections[0]
    section.page_width = Cm(21)
    section.left_margin = Cm(1.5)
    section.right_margin = Cm(1.2)
    return document


class TableColumnWidthTests(unittest.TestCase):
    def test_html_content_widths_natural_manual_and_relative_host_context(self):
        child = {"type": "table", "column_widths": [r"0.5\linewidth"],
                 "rows": [[{"content": [{"type": "text", "text": "child"}]}]]}
        source = {"type": "table", "column_widths": ["4cm", None], "rows": [[
            {"content": [child]}, {"content": [{"type": "text", "text": "Cốc (1)"}]}]]}
        rendered = doc_to_html({"type": "doc", "content": [source]})
        # Relative child is 50% of the parent's *4cm content box*, not of
        # the child table or the A4 text area. Natural labels cannot soft-wrap.
        self.assertIn('width:56.6929133858pt;', rendered)
        self.assertIn('white-space:nowrap', rendered)
        self.assertNotIn('<col style=', rendered)
        manual = doc_to_html({"type": "doc", "content": [{**source, "widths": [0.7, 0.3]}]})
        self.assertIn('<col style="width:70%">', manual)
        self.assertNotIn('width:4cm;', manual)
        # No guessed relative context when the auto parent content box is
        # unknown. The failure must not leak ContextVar state to the next call.
        unknown = {**source, "column_widths": [None, None]}
        from doctree.presentation import UnsupportedPresentation
        with self.assertRaisesRegex(UnsupportedPresentation, 'linewidth'):
            doc_to_html({"type": "doc", "content": [unknown]})
        self.assertEqual(doc_to_html({"type": "doc", "content": [source]}), rendered)

    def test_pdf_table_rules_inherit_parent_size_in_export_and_preview(self):
        # Check the complete stylesheets used by direct PDF and browser preview.
        # The table rule must not compound-shrink nested tables; explicit point
        # spans generated inside cells remain independent of this inherited size.
        export_css = _get_css()
        preview_html = render_exam_preview_html({}, [], paginate_client=False)

        for selector in (".doc-table", ".latex-table"):
            export_rule = re.search(
                rf"{re.escape(selector)}\s*\{{([^}}]*)\}}", export_css
            )
            preview_rule = re.search(
                rf"{re.escape(selector)}\s*\{{([^}}]*)\}}", preview_html
            )
            with self.subTest(selector=selector):
                self.assertIsNotNone(export_rule)
                self.assertIsNotNone(preview_rule)
                self.assertRegex(export_rule.group(1), r"font-size:\s*inherit\s*;")
                self.assertRegex(preview_rule.group(1), r"font-size:\s*inherit\s*;")
                self.assertNotRegex(export_rule.group(1), r"font-size:\s*0\.95em")
                self.assertNotRegex(preview_rule.group(1), r"font-size:\s*0\.95em")

        # Sized spans emitted by TreeDoc remain explicit inside table cells.
        from doctree.write.html import doc_to_html

        table = {
            "type": "table",
            "rows": [[{"content": [
                {"type": "text", "text": "small", "font_size": {
                    "name": "footnotesize", "profile": "examforge-article12-v1",
                }},
                {"type": "text", "text": "regular", "font_size": {
                    "name": "normalsize", "profile": "examforge-article12-v1",
                }},
            ]}]],
        }
        html = doc_to_html({"content": [table]})
        self.assertIn('style="font-size:10pt"', html)
        self.assertIn('style="font-size:12pt"', html)

    def test_parser_preserves_fixed_column_widths_and_nested_braces(self):
        source = r"\begin{tabular}{|p{3cm}|m{2cm}|b{4.5mm}|}a & b & c \\\end{tabular}"
        doc, _ = read_field(source)
        table = next(_find_tables(doc))
        self.assertEqual(table.get("column_widths"), ["3cm", "2cm", "4.5mm"])

    def test_parser_preserves_mixed_fixed_and_automatic_columns(self):
        source = r"\begin{tabular}{p{3cm}c|r}fixed & automatic & automatic \\\end{tabular}"
        doc, _ = read_field(source)
        table = next(_find_tables(doc))
        self.assertEqual(table.get("column_widths"), ["3cm", None, None])

    def test_parser_preserves_fractional_linewidth_and_textwidth_dimensions(self):
        source = r"\begin{tabular}{p{0.35\linewidth}p{0.5\textwidth}}left & right \\\end{tabular}"
        doc, _ = read_field(source)
        table = next(_find_tables(doc))
        self.assertEqual(table.get("column_widths"), [r"0.35\linewidth", r"0.5\textwidth"])

    def test_relative_declared_width_uses_host_linewidth_and_page_textwidth(self):
        # A nested table's \linewidth is its parent cell's available content
        # width. \textwidth continues to refer to the page text block.
        parent_cell_content = 2400
        page_text_width = 10000
        self.assertAlmostEqual(
            _source_width_twips(r"0.35\linewidth", parent_cell_content, page_text_width),
            840,
        )
        self.assertAlmostEqual(
            _source_width_twips(r"0.5\textwidth", parent_cell_content, page_text_width),
            5000,
        )
        self.assertAlmostEqual(
            table_reflow._declared(r"0.35\linewidth", parent_cell_content, page_text_width),
            840,
        )
        self.assertAlmostEqual(
            table_reflow._declared(r"0.5\textwidth", parent_cell_content, page_text_width),
            5000,
        )

    def test_auto_columns_use_longest_explicit_line_and_colspan_naturally(self):
        # This uses the same table placement and measurement contract as the
        # writer, without involving font rendering or Word. A hard break means
        # the heading width is its longest line, not the concatenated source.
        cells = [
            (0, 0, {"content": [{"type": "text", "text": "Step"}]}, 1, 1),
            (0, 1, {"content": [{"type": "text", "text": "0.2"}]}, 1, 1),
            (0, 2, {"content": [{"type": "text", "text": "0.3"}]}, 1, 1),
            (1, 0, {"colspan": 3, "content": [
                {"type": "text", "text": "Temperature before"},
                {"type": "hard_break"},
                {"type": "text", "text": "(°C)"},
            ]}, 1, 3),
            (2, 0, {"content": [{"type": "text", "text": "Step 2, much longer"}]}, 1, 1),
            (2, 1, {"content": [{"type": "text", "text": "10.5"}]}, 1, 1),
            (2, 2, {"content": [{"type": "text", "text": "22.5"}]}, 1, 1),
        ]

        def measure(nodes):
            maximum = line = 0
            for item in nodes:
                if item["type"] == "hard_break":
                    maximum, line = max(maximum, line), 0
                elif item["type"] == "text":
                    line += len(item["text"])
            return max(maximum, line) * 100

        widths = intrinsic_columns(cells, 3, measure, padding=216)
        self.assertEqual(len(widths), 3)
        self.assertTrue(all(width > 0 for width in widths))
        self.assertGreater(widths[0], widths[1])
        # The spanning heading constrains the combined columns; it must not be
        # treated as text belonging only to the first column.
        self.assertGreaterEqual(sum(widths), len("Temperature before") * 100 + 216)

        document = _a4_document()
        add_blocks(document, [{
            "type": "table",
            "align": ["l", "c", "r"],
            "rows": [
                [
                    {"content": [{"type": "text", "text": "Step"}]},
                    {"content": [{"type": "text", "text": "0.2"}]},
                    {"content": [{"type": "text", "text": "0.3"}]},
                ],
                [{"colspan": 3, "align": "c", "content": [
                    {"type": "text", "text": "Temperature before"},
                    {"type": "hard_break"},
                    {"type": "text", "text": "(°C)"},
                ]}],
                [
                    {"content": [{"type": "text", "text": "Step 2, much longer"}]},
                    {"content": [{"type": "text", "text": "10.5"}]},
                    {"content": [{"type": "text", "text": "22.5"}]},
                ],
            ],
        }], {})
        rendered_widths = _column_twips(list(document.element.body.iter(qn("w:tbl")))[0])
        self.assertGreater(rendered_widths[0], rendered_widths[1])
        self.assertGreater(rendered_widths[1], 0)
        self.assertLess(sum(rendered_widths), _twips(DOCX_TEXT_WIDTH_CM))

    def test_docx_fixed_widths_use_requested_measurements(self):
        document = _a4_document()
        figures = type("Figures", (), {"by_id": lambda self: {}})()
        node = {
            "type": "table",
            "column_widths": ["3cm", "2cm"],
            "rows": [[
                {"content": [{"type": "text", "text": "fixed A"}]},
                {"content": [{"type": "text", "text": "fixed B"}]},
            ]],
        }
        add_blocks(document, [node], figures.by_id())
        table = list(document.element.body.iter(qn("w:tbl")))[0]
        columns = _column_twips(table)
        cells = table.find(qn("w:tr")).findall(qn("w:tc"))
        self.assertEqual([_cell_twips(cell) for cell in cells], columns)
        for column, cell, declared_cm in zip(columns, cells, (3, 2)):
            content_width = _twips(declared_cm)
            padding = _cell_horizontal_padding_twips(table, cell)
            border_budget = _cell_border_budget_twips(table, cell)
            self.assertGreaterEqual(column, content_width + padding)
            # Word collapses table borders; allow the two side strokes and
            # integer-twip rounding, without requiring a particular stroke
            # placement convention.
            self.assertLessEqual(
                column - content_width - padding,
                border_budget + 2,
            )

    def test_manual_widths_override_source_dimensions(self):
        document = _a4_document()
        node = {
            "type": "table",
            "column_widths": ["3cm", "2cm"],
            "widths": [0.7, 0.3],
            "rows": [[{"content": []}, {"content": []}]],
        }
        add_blocks(document, [node], {})
        table = list(document.element.body.iter(qn("w:tbl")))[0]
        columns = _column_twips(table)
        total = sum(columns)
        self.assertAlmostEqual(columns[0] / total, 0.7, delta=0.01)
        self.assertAlmostEqual(columns[1] / total, 0.3, delta=0.01)

    def test_mixed_fixed_and_auto_columns_keep_natural_total_when_it_fits(self):
        document = _a4_document()
        node = {
            "type": "table",
            "column_widths": ["3cm", None],
            "rows": [[{"content": []}, {"content": [{"type": "text", "text": "a long automatic column"}]}]],
        }
        add_blocks(document, [node], {})
        table = list(document.element.body.iter(qn("w:tbl")))[0]
        columns = _column_twips(table)
        cell = table.find(qn("w:tr")).findall(qn("w:tc"))[0]
        fixed_content_width = columns[0] - _cell_horizontal_padding_twips(table, cell)
        self.assertGreaterEqual(fixed_content_width, _twips(3))
        self.assertLessEqual(
            fixed_content_width - _twips(3),
            _cell_border_budget_twips(table, cell) + 2,
        )
        self.assertGreater(columns[1], 0)
        self.assertLess(sum(columns), _twips(DOCX_TEXT_WIDTH_CM))
        font_path = ROOT / "assets" / "fonts" / "document" / "times.ttf"
        font = ImageFont.truetype(str(font_path), 12 * 8)
        measured = round(font.getlength("a long automatic column") * 20 / 8)
        self.assertGreaterEqual(columns[1], measured + 216)

    def test_overwide_fixed_columns_fail_clearly_instead_of_clamping(self):
        document = _a4_document()
        node = {
            "type": "table",
            "column_widths": ["20cm", "20cm"],
            "rows": [[{"content": []}, {"content": []}]],
        }
        with self.assertRaisesRegex(ValueError, r"(?i)không tự thu cột khai báo"):
            add_blocks(document, [node], {})

    def test_003_nested_measurement_table_is_retained_and_bounded_by_parent_cell(self):
        source = SOURCE_003.read_text(encoding="utf-8")
        question_start = source.index("% Câu 3", source.index("% Câu 3") + 1)
        question = source[question_start:]
        outer_tex = _balanced_environment(question, "tabular")
        doc, figures = read_field(outer_tex)
        tables = list(_find_tables(doc))
        self.assertEqual(len(tables), 2)
        outer, measurement = tables
        self.assertEqual(len(outer["rows"][0]), 2)
        self.assertIn(measurement.get("column_widths"), (None, [None] * 5))
        all_text = " ".join(_all_text(doc))
        for value in ("Bước 1", "Bước 2"):
            self.assertIn(value, all_text)
        formula_tex = " ".join(node["tex"] for node in _all_nodes(doc, "math"))
        for value in ("22{,}5", "42{,}6", "24{,}5", "36{,}5"):
            self.assertIn(value, formula_tex)

        # Tiny valid image data lets python-docx build the real table/cell XML;
        # no TikZ or image renderer is invoked.
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p7sAAAAASUVORK5CYII="
        )
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "tiny.png"
            image.write_bytes(png)
            for row in figures.rows:
                row["storage_path"] = str(image)
            document = _a4_document()
            legacy_doc = deepcopy(doc)
            # Keep this regression focused on nested Word grid widths. The
            # parsed source now carries TeX spacing that Phase 4A refuses to
            # approximate in DOCX.
            _without_tex_spacing(legacy_doc)
            with patch("doctree.write.docx._resolve_path", return_value=str(image)):
                add_blocks(document, legacy_doc["content"], figures.by_id())
            word_tables = list(document.element.body.iter(qn("w:tbl")))
            self.assertEqual(len(word_tables), 2)
            parent_table = word_tables[0]
            parent_widths = _column_twips(parent_table)
            row = parent_table.find(qn("w:tr"))
            parent_cell = row.find(qn("w:tc"))
            self.assertIsNotNone(parent_cell)
            parent_inner_width = _cell_content_box_twips(parent_table, parent_cell)
            child_width = sum(_column_twips(word_tables[1]))
            self.assertGreater(parent_inner_width, 0)
            self.assertGreater(child_width, 0)
            self.assertLessEqual(child_width, parent_inner_width,
                                 f"nested grid {child_width} twips exceeds parent cell {parent_inner_width}; parent grid={parent_widths}")

    def test_018_unit_headers_remain_grouped_in_natural_width_html_table(self):
        source = (ROOT / "test_latex" / "018.tex").read_text(encoding="utf-8")
        doc, figures = read_field(source)
        target = next(
            table for table in _find_tables(doc)
            if "Nhiệt độ khí" in " ".join(_all_text(table))
        )
        rendered = doc_to_html({"content": [target]}, figures.by_id())
        # The source uses automatic c columns and nested one-column headers.
        # Keep these automatic so the browser can size each heading from the
        # complete two-line label, including its unit, instead of page width.
        self.assertNotRegex(rendered, r"<col[^>]*style=\"width:(?!auto)[^\"]+\"")
        self.assertNotRegex(rendered, r"style=\"[^\"]*width:(?:\d|calc\()")
        self.assertIn("Nhiệt độ khí</td>", rendered)
        self.assertIn(r"trong xilanh (\({^\circ\mathrm{C}}\))", rendered)
        self.assertIn("Thể tích khí</td>", rendered)
        self.assertIn(r"trong xilanh (\({V \, \mathrm{ml}}\))", rendered)

    def test_source_dimensions_survive_tex_roundtrip_and_html_rendering(self):
        source = r"\begin{tabular}{p{3cm}c}fixed & automatic \\\end{tabular}"
        doc, figures = read_field(source)
        emitted = block_tex(doc["content"], figures.by_id())
        self.assertIn(r"p{3cm}", emitted)
        reparsed, _ = read_field(emitted)
        original_table = next(_find_tables(doc))
        roundtrip_table = next(_find_tables(reparsed))
        self.assertEqual(roundtrip_table.get("column_widths"), original_table.get("column_widths"))

        rendered = doc_to_html(doc, figures.by_id())
        self.assertIn('class="doc-cell-fixed" style="width:3cm;', rendered)
        self.assertIn("width:auto;table-layout:auto", rendered)
        self.assertNotIn("<col style=", rendered, "source content widths must not be used as outer grid widths")


def _all_nodes(node, kind):
    if isinstance(node, dict):
        if node.get("type") == kind:
            yield node
        for value in node.values():
            yield from _all_nodes(value, kind)
    elif isinstance(node, list):
        for value in node:
            yield from _all_nodes(value, kind)


if __name__ == "__main__":
    unittest.main()
