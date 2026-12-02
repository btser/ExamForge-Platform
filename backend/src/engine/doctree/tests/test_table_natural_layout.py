"""Regression tests for naturally measured table widths and cell alignment.

The checks inspect the parsed tree and DOCX XML. They do not launch Word,
MathType, TikZ, Pandoc, or a database.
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
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from PIL import ImageFont

from doctree.read.tex import read_field
from doctree.schema import validate
from doctree.write.docx import add_blocks
from doctree.write.html import doc_to_html
from lxml import html as html_parser


ROOT = Path(__file__).resolve().parents[5]
SOURCE_003 = ROOT / "test_latex" / "003.tex"
TIMES_REGULAR = ROOT / "assets" / "fonts" / "document" / "times.ttf"
TIMES_BOLD = ROOT / "assets" / "fonts" / "document" / "timesbd.ttf"
CAMBRIA_MATH = ROOT / "assets" / "fonts" / "document" / "CambriaMath.ttf"


def _tables(node):
    if isinstance(node, dict):
        if node.get("type") == "table":
            yield node
        for value in node.values():
            yield from _tables(value)
    elif isinstance(node, list):
        for value in node:
            yield from _tables(value)


def _without_tex_spacing(value):
    if isinstance(value, dict):
        value.pop("tex_spacing", None)
        value.pop("spacing_after", None)
        for child in value.values():
            _without_tex_spacing(child)
    elif isinstance(value, list):
        for child in value:
            _without_tex_spacing(child)


def _balanced_tabular(source: str) -> str:
    token = re.compile(r"\\(?P<action>begin|end)\{tabular\}")
    matches = list(token.finditer(source))
    depth = 0
    for match in matches:
        if match.group("action") != "begin":
            continue
        start = match.start()
        for inner in matches[matches.index(match):]:
            depth += 1 if inner.group("action") == "begin" else -1
            if depth == 0:
                return source[start:inner.end()]
    raise AssertionError("003 measurement tabular environment was not closed")


def _003_table_tree():
    source = SOURCE_003.read_text(encoding="utf-8")
    marker = source.index("Bảng kết quả thực nghiệm thu được:")
    fragment = _balanced_tabular(source[marker:])
    return read_field(fragment)


def _a4_document(font_size=12):
    document = Document()
    section = document.sections[0]
    section.page_width = Cm(21)
    section.left_margin = Cm(1.5)
    section.right_margin = Cm(1.2)
    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(font_size)
    return document


def _twips(value: float) -> int:
    return round(value / 914400 * 1440)


def _grid_widths(table):
    grid = table.find(qn("w:tblGrid"))
    return [int(column.get(qn("w:w"))) for column in grid.findall(qn("w:gridCol"))]


def _paragraph_jc(cell):
    paragraph = next(iter(cell.findall(qn("w:p"))), None)
    if paragraph is None:
        return None
    ppr = paragraph.find(qn("w:pPr"))
    jc = ppr.find(qn("w:jc")) if ppr is not None else None
    return jc.get(qn("w:val")) if jc is not None else None


def _span(cell):
    props = cell.find(qn("w:tcPr"))
    grid_span = props.find(qn("w:gridSpan")) if props is not None else None
    return int(grid_span.get(qn("w:val"))) if grid_span is not None else 1


def _cell_margins_twips(cell, table):
    """Read effective left/right cell padding from OOXML, using Word default."""
    cell_props = cell.find(qn("w:tcPr"))
    cell_margins = cell_props.find(qn("w:tcMar")) if cell_props is not None else None
    table_props = table.find(qn("w:tblPr"))
    table_margins = table_props.find(qn("w:tblCellMar")) if table_props is not None else None
    values = []
    for edge, logical in (("left", "start"), ("right", "end")):
        value = None
        for margins in (cell_margins, table_margins):
            if margins is None:
                continue
            item = margins.find(qn("w:" + logical))
            if item is None:
                item = margins.find(qn("w:" + edge))
            if item is not None:
                value = int(item.get(qn("w:w"), "0"))
                break
        values.append(108 if value is None else value)
    return sum(values)


def _measure_source_cell_twips(cell_node, points=12):
    """Independent Pillow width for text and visible symbols in 003 headers."""
    regular = ImageFont.truetype(str(TIMES_REGULAR), round(points * 8))
    math_font = ImageFont.truetype(str(CAMBRIA_MATH), round(points * 8))
    total = 0.0
    for item in cell_node.get("content", []):
        if item.get("type") == "text":
            total += regular.getlength(item.get("text", "")) * 20 / 8
        elif item.get("type") == "math":
            visible = re.sub(r"\\(?:mathrm|text|mathbf|mathit)\b", "", item.get("tex", ""))
            visible = re.sub(r"\\circ\b", "°", visible)
            visible = re.sub(r"\\([A-Za-z]+)", lambda match: {"degree": "°"}.get(match[1], "◇"), visible)
            visible = re.sub(r"[{}^_$]", "", visible)
            total += math_font.getlength(visible) * 20 / 8
    return round(total)


def _word_fixture(tree, figures):
    # The source includes a TikZ figure. A 1px PNG only lets python-docx build
    # the enclosing layout table; no figure renderer is involved.
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p7sAAAAASUVORK5CYII="
    )
    with tempfile.TemporaryDirectory() as directory:
        image = Path(directory) / "tiny.png"
        image.write_bytes(png)
        for row in figures.rows:
            row["storage_path"] = str(image)
        document = _a4_document()
        legacy_tree = deepcopy(tree)
        # These tests isolate the pre-existing Word width/alignment algorithm;
        # source spacing is explicitly unsupported by the Phase 4A writer.
        _without_tex_spacing(legacy_tree)
        with patch("doctree.write.docx._resolve_path", return_value=str(image)):
            add_blocks(document, legacy_tree["content"], figures.by_id())
        return document


def _natural_table_width(text, font_size=12, bold=False):
    document = _a4_document(font_size)
    font_path = TIMES_BOLD if bold else TIMES_REGULAR
    if not font_path.exists():
        raise unittest.SkipTest("Times New Roman font files are not installed")
    node = {
        "type": "table",
        "rows": [[{"content": [{"type": "text", "text": text,
                                  **({"marks": ["bold"]} if bold else {})}]}]],
    }
    add_blocks(document, [node], {})
    table = next(document.element.body.iter(qn("w:tbl")))
    width = sum(_grid_widths(table))
    font = ImageFont.truetype(str(font_path), round(font_size * 8))
    measured_px = font.getlength(text)
    return width, round(measured_px * 20 / 8)


class TableNaturalLayoutTests(unittest.TestCase):
    def test_html_alignment_skips_columns_occupied_by_rowspan(self):
        tree = {"type": "doc", "content": [{
            "type": "table", "align": ["l", "c", "r"], "rows": [
                [{"rowspan": 2, "content": [{"type": "text", "text": "A"}]},
                 {"content": [{"type": "text", "text": "B"}]},
                 {"content": [{"type": "text", "text": "C"}]}],
                [{"content": [{"type": "text", "text": "D"}]},
                 {"content": [{"type": "text", "text": "E"}]}],
            ],
        }]}
        rendered = html_parser.fromstring(doc_to_html(tree, {}))
        cells = rendered.xpath(".//tr[2]/td")
        self.assertEqual(len(cells), 2)
        self.assertIn("text-align:center", cells[0].get("style", ""))
        self.assertIn("text-align:right", cells[1].get("style", ""))

    def test_real_003_parser_retains_lcccc_columns_and_centered_merged_headers(self):
        tree, _ = _003_table_tree()
        outer, data = list(_tables(tree))
        self.assertEqual(data["align"], ["l", "c", "c", "c", "c"])
        first_header = data["rows"][0][1]
        second_header = data["rows"][0][2]
        self.assertEqual(first_header.get("colspan"), 2)
        self.assertEqual(second_header.get("colspan"), 2)
        self.assertEqual(first_header.get("align"), "c")
        self.assertEqual(second_header.get("align"), "c")
        self.assertEqual(outer["align"], ["c", "c"])

    def test_multicolumn_alignment_overrides_default_and_survives_schema_validation(self):
        source = r"""\begin{tabular}{|r|l|c|}\hline
\multicolumn{2}{c|}{Merged center} & centered \\ \hline
right & left & center \\ \hline\end{tabular}"""
        tree, figures = read_field(source)
        table = next(_tables(tree))
        self.assertEqual(table["align"], ["r", "l", "c"])
        self.assertEqual(table["rows"][0][0].get("align"), "c")
        self.assertEqual(validate(tree), [])
        invalid = {**tree, "content": [{**table, "rows": [[
            {**table["rows"][0][0], "align": "justify"},
            *table["rows"][0][1:],
        ], *table["rows"][1:]]}]}
        self.assertTrue(validate(invalid), "invalid per-cell alignment must fail schema validation")

        document = _a4_document()
        add_blocks(document, tree["content"], figures.by_id())
        table_xml = next(document.element.body.iter(qn("w:tbl")))
        first_row = table_xml.find(qn("w:tr"))
        cells = first_row.findall(qn("w:tc"))
        self.assertEqual([_span(cell) for cell in cells], [2, 1])
        self.assertEqual([_paragraph_jc(cell) for cell in cells], ["center", "center"])

    def test_docx_applies_default_alignment_to_every_data_cell(self):
        tree, figures = _003_table_tree()
        document = _word_fixture(tree, figures)
        all_tables = list(document.element.body.iter(qn("w:tbl")))
        self.assertEqual(len(all_tables), 2)
        data_table = all_tables[1]
        rows = data_table.findall(qn("w:tr"))

        # The left label column follows `l`; four measurement columns follow `c`.
        for row in rows[1:]:
            cells = row.findall(qn("w:tc"))
            self.assertEqual(len(cells), 5)
            self.assertEqual(_paragraph_jc(cells[0]), "left")
            for cell in cells[1:]:
                self.assertEqual(_paragraph_jc(cell), "center")

    def test_nested_table_alignment_is_independent_of_parent_column_alignment(self):
        source = r"""\begin{tabular}{r}
\begin{tabular}{|l|c|}\hline left & center \\ \hline\end{tabular} \\ \end{tabular}"""
        tree, figures = read_field(source)
        outer, inner = list(_tables(tree))
        self.assertEqual(outer["align"], ["r"])
        self.assertEqual(inner["align"], ["l", "c"])
        document = _a4_document()
        add_blocks(document, tree["content"], figures.by_id())
        tables = list(document.element.body.iter(qn("w:tbl")))
        nested_cells = tables[1].find(qn("w:tr")).findall(qn("w:tc"))
        self.assertEqual([_paragraph_jc(cell) for cell in nested_cells], ["left", "center"])

    def test_pure_automatic_table_uses_natural_width_when_it_fits(self):
        width, measured = _natural_table_width("Bước 1")
        self.assertGreaterEqual(width, measured + 216)
        self.assertLess(width, round((21 - 1.5 - 1.2) / 2.54 * 1440))

    def test_natural_width_uses_glyph_metrics_size_and_bold_weight(self):
        narrow, _ = _natural_table_width("iiii")
        wide, _ = _natural_table_width("WWWW")
        regular, _ = _natural_table_width("MMMM", font_size=12)
        larger, _ = _natural_table_width("MMMM", font_size=18)
        normal_weight, _ = _natural_table_width("MMMM", font_size=12)
        bold_weight, _ = _natural_table_width("MMMM", font_size=12, bold=True)
        self.assertGreater(wide, narrow)
        self.assertGreater(larger, regular)
        self.assertGreater(bold_weight, normal_weight)

    def test_003_short_label_cell_fits_independent_times_measurement_and_header_spans_fit(self):
        tree, figures = _003_table_tree()
        document = _word_fixture(tree, figures)
        tables = list(document.element.body.iter(qn("w:tbl")))
        self.assertEqual(len(tables), 2)
        outer, data = tables
        outer_width = sum(_grid_widths(outer))
        outer_parent_cell = outer.find(qn("w:tr")).findall(qn("w:tc"))[0]
        parent_inner = int(outer_parent_cell.find(qn("w:tcPr")).find(qn("w:tcW")).get(qn("w:w")))
        data_widths = _grid_widths(data)
        self.assertLessEqual(sum(data_widths), parent_inner)
        self.assertLessEqual(outer_width, round((21 - 1.5 - 1.2) / 2.54 * 1440))

        first_data_cell = data.find(qn("w:tr")).findall(qn("w:tc"))[0]
        font = ImageFont.truetype(str(TIMES_REGULAR), 12 * 8)
        label_width = round(font.getlength("Bước 1") * 20 / 8)
        actual_padding = _cell_margins_twips(first_data_cell, data)
        self.assertGreaterEqual(data_widths[0], label_width + actual_padding)

        header_row = data.findall(qn("w:tr"))[0]
        header_cells = header_row.findall(qn("w:tc"))
        self.assertEqual([_span(cell) for cell in header_cells], [1, 2, 2])
        # Measure plain text in bundled Times and formula symbols in bundled
        # Cambria Math; the title is intentionally mixed-font in the source.
        source_data = list(_tables(tree))[1]
        for cell, source_cell, start in zip(header_cells[1:], source_data["rows"][0][1:], (1, 3)):
            span = _span(cell)
            available = sum(data_widths[start:start + span])
            required = _measure_source_cell_twips(source_cell) + _cell_margins_twips(cell, data)
            self.assertGreaterEqual(available, required, str(source_cell["content"]))

    def test_fixed_column_leaves_span_deficit_to_automatic_columns(self):
        source = r"""\begin{tabular}{|p{1cm}|c|c|}
\multicolumn{2}{c|}{A deliberately wide merged heading} & last \\ \hline
x & y & z \\ \end{tabular}"""
        tree, figures = read_field(source)
        document = _a4_document()
        add_blocks(document, tree["content"], figures.by_id())
        table = next(document.element.body.iter(qn("w:tbl")))
        widths = _grid_widths(table)
        # p{1cm} specifies the content box; grid also contains cell margins
        # and the inward halves of the two 0.5pt borders (10 twips).
        self.assertAlmostEqual(widths[0], round(1 / 2.54 * 1440) + 216 + 10, delta=3)
        merged = table.findall(qn("w:tr"))[0].findall(qn("w:tc"))[0]
        self.assertEqual(_span(merged), 2)
        merged_available = sum(widths[0:2])
        font = ImageFont.truetype(str(TIMES_REGULAR), 12 * 8)
        required = round(font.getlength("A deliberately wide merged heading") * 20 / 8)
        required += _cell_margins_twips(merged, table)
        self.assertGreaterEqual(merged_available, required)
        section = document.sections[0]
        host = round((section.page_width.twips - section.left_margin.twips - section.right_margin.twips))
        self.assertLessEqual(sum(widths), host)

    def test_manual_and_source_width_priorities_still_override_natural_measurement(self):
        document = _a4_document()
        node = {
            "type": "table",
            "column_widths": ["3cm", "2cm"],
            "widths": [0.7, 0.3],
            "rows": [[
                {"content": [{"type": "text", "text": "a"}]},
                {"content": [{"type": "text", "text": "a very wide label"}]},
            ]],
        }
        add_blocks(document, [node], {})
        table = next(document.element.body.iter(qn("w:tbl")))
        widths = _grid_widths(table)
        self.assertAlmostEqual(widths[0] / sum(widths), 0.7, delta=0.01)
        self.assertAlmostEqual(widths[1] / sum(widths), 0.3, delta=0.01)

        source_document = _a4_document()
        source_node = {**node, "widths": [], "rows": [[{"content": []}, {"content": []}]]}
        add_blocks(source_document, [source_node], {})
        source_table = next(source_document.element.body.iter(qn("w:tbl")))
        source_widths = _grid_widths(source_table)
        self.assertAlmostEqual(source_widths[0], round(3 / 2.54 * 1440) + 216 + 10, delta=3)
        self.assertAlmostEqual(source_widths[1], round(2 / 2.54 * 1440) + 216 + 10, delta=3)


if __name__ == "__main__":
    unittest.main()
