"""Regressions for source table border metadata and nested table export."""
from __future__ import annotations

import unittest
from copy import deepcopy
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

from doctree.read.tex import read_field
from doctree.read.tex_presentation import UnsupportedPresentation
from doctree.schema import validate
from doctree.write.docx import add_blocks
from doctree.write.html import doc_to_html
from doctree.write.tex import block_tex

ROOT = Path(__file__).resolve().parents[5]
SOURCE_003 = ROOT / "test_latex" / "003.tex"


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


def _table_borders(table):
    properties = getattr(table, "tblPr", None)
    if properties is None and hasattr(table, "_tbl"):
        properties = table._tbl.tblPr
    borders = properties.find(qn("w:tblBorders"))
    if borders is None:
        return {}
    return {edge.tag.rsplit("}", 1)[-1]: edge.get(qn("w:val")) for edge in borders}


class TableBorderTests(unittest.TestCase):
    def test_nested_grid_rules_do_not_make_outer_layout_table_grid(self):
        source = r"""\begin{tabular}{@{}c@{\qquad}c@{}}
\begin{tabular}{|c|c|}\hline inner A & inner B \\\hline\end{tabular}
& adjacent content \\
\end{tabular}"""
        doc, _ = read_field(source)
        outer, inner = list(_tables(doc))
        self.assertEqual(outer.get("borders"), "none")
        self.assertEqual(inner.get("borders"), "grid")

    def test_unsupported_pipe_inside_column_spacing_argument_is_rejected(self):
        source = r"\begin{tabular}{@{|}c@{}c}left & right \\\end{tabular}"
        with self.assertRaises(UnsupportedPresentation):
            read_field(source)

    def test_horizontal_rules_without_vertical_pipes_still_request_grid(self):
        source = r"\begin{tabular}{cc}\hline left & right \\\hline\end{tabular}"
        doc, _ = read_field(source)
        self.assertEqual(next(_tables(doc)).get("borders"), "grid")

    def test_top_level_cline_and_repeated_column_spec_rules_request_grid(self):
        for source in (
            r"\begin{tabular}{cc}left & right \\\cline{1-2}\end{tabular}",
            r"\begin{tabular}{*{2}{|c|}}left & right \\\end{tabular}",
        ):
            with self.subTest(source=source):
                doc, _ = read_field(source)
                self.assertEqual(next(_tables(doc)).get("borders"), "grid")

    def test_schema_accepts_border_modes_and_rejects_unknown_values(self):
        table = {"type": "table", "rows": [[{"content": []}]]}
        doc = {"type": "doc", "content": [table]}
        self.assertEqual(validate(doc), [])  # legacy documents default to grid
        for mode in ("none", "grid"):
            self.assertEqual(validate({"type": "doc", "content": [{**table, "borders": mode}]}), [])
        errors = validate({"type": "doc", "content": [{**table, "borders": "partial"}]})
        self.assertTrue(errors, "unsupported border mode must not silently pass schema validation")

    def test_docx_layout_table_has_six_nil_edges_and_nested_data_table_keeps_grid(self):
        source = r"""\begin{tabular}{cc}
\begin{tabular}{|c|c|}\hline inner A & inner B \\\hline\end{tabular}
& adjacent content \\
\end{tabular}"""
        doc, figures = read_field(source)
        document = Document()
        add_blocks(document, doc["content"], figures.by_id())
        word_tables = list(document.element.body.iter(qn("w:tbl")))
        self.assertEqual(len(word_tables), 2)

        outer_borders = _table_borders(word_tables[0])
        self.assertEqual(
            outer_borders,
            {edge: "nil" for edge in ("top", "left", "bottom", "right", "insideH", "insideV")},
        )
        # The inner table retains the Table Grid style, while the layout table
        # is explicitly borderless even if inherited styles later change.
        inner_style = word_tables[1].find(qn("w:tblPr")).find(qn("w:tblStyle"))
        self.assertEqual(inner_style.get(qn("w:val")), "TableGrid")

    def test_real_003_layout_table_is_borderless_and_measurement_grid_is_not(self):
        source = SOURCE_003.read_text(encoding="utf-8")
        first = source.index("% Câu 3")
        question = source[source.index("% Câu 3", first + 1):]
        begin = question.index(r"\begin{tabular}")
        depth = 0
        import re
        tokens = re.compile(r"\\(?P<action>begin|end)\{tabular\}")
        for match in tokens.finditer(question, begin):
            depth += 1 if match.group("action") == "begin" else -1
            if depth == 0:
                outer_source = question[begin:match.end()]
                break
        else:
            self.fail("003 outer tabular environment was not closed")
        doc, _ = read_field(outer_source)
        outer, inner = list(_tables(doc))
        self.assertEqual(outer.get("borders"), "none")
        self.assertEqual(inner.get("borders"), "grid")

    def test_legacy_table_without_border_metadata_keeps_grid_style(self):
        document = Document()
        add_blocks(document, [{
            "type": "table",
            "rows": [[{"content": [{"type": "text", "text": "legacy"}]}]],
        }], {})
        table = next(document.element.body.iter(qn("w:tbl")))
        style = table.find(qn("w:tblPr")).find(qn("w:tblStyle"))
        self.assertEqual(style.get(qn("w:val")), "TableGrid")

    def test_border_mode_survives_tex_and_html_roundtrip(self):
        source = r"""\begin{tabular}{@{}c@{\qquad}c@{}}
\begin{tabular}{|c|c|}\hline inner A & inner B \\\hline\end{tabular}
& adjacent content \\
\end{tabular}"""
        doc, figures = read_field(source)
        emitted = block_tex(doc["content"], figures.by_id())
        self.assertIn(r"\setlength{\tabcolsep}{6pt}", emitted)
        self.assertIn(r"\begin{tabular}{@{}c@{\hspace{2em}}c@{}}", emitted)
        self.assertIn(r"\begin{tabular}{|c|c|}", emitted)
        reparsed, _ = read_field(emitted)
        outer, inner = list(_tables(reparsed))
        self.assertEqual(outer.get("borders"), "none")
        self.assertEqual(inner.get("borders"), "grid")
        self.assertEqual(outer.get("tex_spacing"), next(_tables(doc)).get("tex_spacing"))

        rendered_with_spacing = doc_to_html(doc, figures.by_id())
        self.assertIn('data-borders="none"', rendered_with_spacing)
        self.assertIn("padding-right:", rendered_with_spacing)
        legacy_doc = deepcopy(doc)
        _without_tex_spacing(legacy_doc)
        rendered = doc_to_html(legacy_doc, figures.by_id())
        html_tables = rendered.split("<table")
        self.assertGreaterEqual(len(html_tables), 3)
        outer_html = html_tables[1].split("</table>", 1)[0]
        inner_html = html_tables[2].split("</table>", 1)[0]
        self.assertIn('data-borders="none"', outer_html)
        self.assertIn('table-layout:auto;border:none', outer_html)
        self.assertIn('data-borders="grid"', inner_html)
        self.assertEqual(inner_html.count('style="border:1px solid #999;'), 2)


if __name__ == "__main__":
    unittest.main()
