"""Regression tests for nested LaTeX tabular parsing and preservation.

The fixtures exercise real source structure and inspect semantic values rather
than parser implementation details. No TikZ compilation, native Office app, or
database is used.
"""
from __future__ import annotations

import base64
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn

from doctree.read.tex import BadSource, read_field
from doctree.schema import validate
from doctree.write.docx import add_blocks
from doctree.write.tex import block_tex


ROOT = Path(__file__).resolve().parents[5]
SOURCE_003 = ROOT / "test_latex" / "003.tex"


def _environment_fragment(source: str, environment: str, occurrence: int = 0) -> str:
    """Return one complete nested environment without relying on brace regexes."""
    token = re.compile(rf"\\(?P<action>begin|end)\{{{re.escape(environment)}\}}")
    matches = list(token.finditer(source))
    start_match = matches[occurrence]
    if start_match.group("action") != "begin":
        raise AssertionError("selected token is not an environment start")
    depth = 0
    for match in matches[occurrence:]:
        depth += 1 if match.group("action") == "begin" else -1
        if depth == 0:
            return source[start_match.start():match.end()]
    raise AssertionError(f"unterminated {environment} environment")


def _find_tables(node):
    if isinstance(node, dict):
        if node.get("type") == "table":
            yield node
        for value in node.values():
            yield from _find_tables(value)
    elif isinstance(node, list):
        for value in node:
            yield from _find_tables(value)


def _all_text(node):
    if isinstance(node, dict):
        if node.get("type") == "text":
            yield node.get("text", "")
        for value in node.values():
            yield from _all_text(value)
    elif isinstance(node, list):
        for value in node:
            yield from _all_text(value)


def _all_nodes(node, kind):
    if isinstance(node, dict):
        if node.get("type") == kind:
            yield node
        for value in node.values():
            yield from _all_nodes(value, kind)
    elif isinstance(node, list):
        for value in node:
            yield from _all_nodes(value, kind)


def _logical_row_width(row):
    return sum(cell.get("colspan", 1) for cell in row)


class TexNestedTableTests(unittest.TestCase):
    def test_real_003_question_ii_3_keeps_inner_measurement_table_and_adjacent_tikz(self):
        source = SOURCE_003.read_text(encoding="utf-8")
        question = source[source.index("% Câu 3", source.index("% Câu 3") + 1):]
        # The question's first tabular is the outer two-cell layout. Its first
        # cell contains the actual five-column measurement table; TikZ stays a
        # figure placeholder and is never compiled by this test.
        outer = _environment_fragment(question, "tabular")
        doc, figures = read_field(outer)

        tables = list(_find_tables(doc))
        self.assertEqual(len(tables), 2, "outer layout and inner measurement table must survive")
        outer_table, measurements = tables
        self.assertEqual(len(outer_table["rows"]), 1)
        self.assertEqual(len(outer_table["rows"][0]), 2)
        outer_cells = outer_table["rows"][0]
        self.assertEqual(outer_cells[0]["content"][0]["type"], "table")
        self.assertEqual(outer_cells[1]["content"][0]["type"], "image_inline")
        self.assertEqual(len(measurements["rows"]), 4)
        self.assertEqual([_logical_row_width(row) for row in measurements["rows"]],
                         [5, 5, 5, 5])

        # Header grouping is local to the inner table: the outer two cells
        # remain two cells, while the first measurement header spans two.
        first_header = measurements["rows"][0]
        self.assertEqual(first_header[1].get("colspan"), 2)
        self.assertEqual(first_header[2].get("colspan"), 2)
        self.assertNotIn("colspan", outer_cells[0])
        self.assertNotIn("colspan", outer_cells[1])

        flattened = " ".join(_all_text(doc))
        for value in ("Nhiệt độ lúc đầu", "Cốc (1)", "Cốc (2)"):
            self.assertIn(value, flattened)
        formula_tex = " ".join(node["tex"] for node in _all_nodes(doc, "math"))
        for value in ("22{,}5", "42{,}6", "24{,}5", "36{,}5"):
            self.assertIn(value, formula_tex)
        self.assertTrue(figures.rows, "TikZ must remain represented as a figure, without compilation")
        figure_ids = {row["id"] for row in figures.rows}
        self.assertEqual(validate(doc, figure_ids), [])

    def test_nested_table_does_not_replace_surrounding_cell_text_and_keeps_escaped_ampersand(self):
        source = r"""\begin{tabular}{p{2cm}c}
before A \& B \begin{tabular}{|c|c|}
\hline \multicolumn{2}{|c|}{inner heading} \\ \hline
left & right \\ \hline
\end{tabular} after & final \\
tail & end \\
\end{tabular}"""
        doc, _ = read_field(source)
        tables = list(_find_tables(doc))
        self.assertEqual(len(tables), 2)
        outer = tables[0]
        self.assertEqual([len(row) for row in outer["rows"]], [2, 2])
        first = outer["rows"][0][0]
        self.assertEqual(first["content"][0]["text"], "before A & B")
        self.assertEqual(first["content"][1]["type"], "table")
        self.assertEqual(first["content"][2]["text"], "after")
        self.assertEqual(outer["rows"][0][1]["content"][0]["text"], "final")
        self.assertEqual(outer["rows"][1][0]["content"][0]["text"], "tail")
        self.assertEqual(outer["rows"][1][1]["content"][0]["text"], "end")
        inner = tables[1]
        self.assertEqual(inner["rows"][0][0].get("colspan"), 2)
        self.assertNotIn("colspan", first)
        self.assertEqual(validate(doc), [])

    def test_tex_write_read_roundtrip_escapes_text_ampersand_but_preserves_math(self):
        source = r"\begin{tabular}{c|c}A \& B & $x&y$ \\\end{tabular}"
        original, figures = read_field(source)
        emitted = block_tex(original["content"], figures.by_id())
        self.assertIn(r"A \& B", emitted)
        self.assertIn("$x&y$", emitted)

        reparsed, _ = read_field(emitted)
        original_table = next(_find_tables(original))
        roundtrip_table = next(_find_tables(reparsed))
        self.assertEqual([_logical_row_width(row) for row in roundtrip_table["rows"]],
                         [_logical_row_width(row) for row in original_table["rows"]])
        self.assertEqual("".join(_all_text(roundtrip_table["rows"][0][0]["content"])),
                         "A & B")
        self.assertIn({"type": "math", "tex": "x&y"},
                      roundtrip_table["rows"][0][1]["content"])

    def test_cells_preserve_lists_minipages_math_and_image_references(self):
        source = r"""\begin{tabular}{p{2cm}c}
\begin{itemize}\item List text $x^2$ and \includegraphics{tiny.png}\end{itemize}
& \begin{minipage}[t]{0.5\linewidth}Mini text $y_1$ and \includegraphics{mini.png}\end{minipage} \\
\end{tabular}"""
        doc, figures = read_field(source)
        table = next(_find_tables(doc))
        left, right = table["rows"][0]
        self.assertEqual([node["type"] for node in left["content"]], ["list"])
        list_item = left["content"][0]["items"][0][0]
        self.assertEqual(list_item["type"], "paragraph")
        self.assertIn({"type": "math", "tex": "x^2"}, list_item["content"])
        self.assertEqual(len(list_item["content"]), 4)
        self.assertEqual(list_item["content"][-1]["type"], "image_inline")
        self.assertEqual([node["type"] for node in right["content"]], ["columns"])
        column = right["content"][0]["columns"][0]
        self.assertEqual(column["width"], 0.5)
        self.assertEqual(column["content"][0]["type"], "paragraph")
        self.assertIn({"type": "math", "tex": "y_1"}, column["content"][0]["content"])
        self.assertEqual(len(figures.rows), 2)
        figure_ids = {row["id"] for row in figures.rows}
        self.assertEqual(len(list(_all_nodes(doc, "image_inline"))), 2)
        self.assertEqual(validate(doc, figure_ids), [])

    def test_balanced_column_specs_do_not_leak_syntax_into_cell_text(self):
        for spec, expected_cells in (
            (r"p{2cm}l", ["long", "left"]),
            (r"m{1.2cm}b{3cm}c", ["middle", "bottom", "center"]),
            (r"@{}l@{\quad}c@{}", ["one", "two"]),
            (r">{\bfseries}p{2cm}<{}c", ["bold cell", "plain"]),
            (r"*{2}{c|}", ["first", "second"]),
        ):
            with self.subTest(spec=spec):
                separators = " & ".join(expected_cells)
                source = rf"\begin{{tabular}}{{{spec}}}{separators} \\\end{{tabular}}"
                doc, _ = read_field(source)
                table = next(_find_tables(doc))
                self.assertEqual(len(table["rows"][0]), len(expected_cells))
                actual = ["".join(_all_text(cell["content"])) for cell in table["rows"][0]]
                self.assertEqual(actual, expected_cells)
                self.assertEqual(validate(doc), [])

    def test_unbalanced_column_spec_fails_explicitly_instead_of_truncating_table(self):
        source = r"\begin{tabular}{p{2cm l}visible cell \\\end{tabular}"
        with self.assertRaises(BadSource):
            read_field(source)

    def test_table_depth_limit_cannot_be_bypassed_through_lists_or_columns(self):
        def table(content):
            return {"type": "table", "rows": [[{"content": content}]]}

        too_deep = {
            "type": "doc",
            "content": [table([{
                "type": "columns",
                "columns": [{"width": 1, "content": [table([{
                    "type": "list",
                    "items": [[table([{
                        "type": "columns",
                        "columns": [{"width": 1, "content": [table([
                            {"type": "text", "text": "depth five"},
                        ])]}],
                    }])]],
                }])]}],
            }])],
        }
        errors = validate(too_deep)
        self.assertTrue(any("bảng lồng sâu quá 3 cấp" in error for error in errors), errors)

    def test_schema_and_docx_writer_keep_nested_content_math_and_picture_relationships(self):
        source = r"""\begin{tabular}{c|c}
outer before $z$ \begin{tabular}{c|c}\multicolumn{2}{c}{header} \\
left & right \\
\end{tabular} outer after
\begin{itemize}\item list item $x$ and \includegraphics{list.png}\end{itemize}
\begin{minipage}[t]{0.5\linewidth}minipage text $y$ and \includegraphics{mini.png}\end{minipage}
& \includegraphics{tiny.png} \\
\end{tabular}"""
        doc, figures = read_field(source)
        # Provide a tiny valid PNG, while stubbing only path resolution. This
        # exercises python-docx table and image relationship creation without
        # accessing a user's storage or invoking external renderers.
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p7sAAAAASUVORK5CYII="
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            image_path = Path(temp_dir) / "tiny.png"
            image_path.write_bytes(png)
            for row in figures.rows:
                row["storage_path"] = str(image_path)
            errors = validate(doc, {row["id"] for row in figures.rows})
            self.assertEqual(errors, [])

            document = Document()
            math_batch = []
            with patch("doctree.write.docx._resolve_path", return_value=str(image_path)):
                add_blocks(document, doc["content"], figures.by_id(), math_batch)
            self.assertEqual(len(list(document.element.body.iter(qn("w:tbl")))), 3,
                             "outer, nested-data, and minipage layout tables must all be written")
            image_rels = [rel for rel in document.part.rels.values() if rel.reltype == RT.IMAGE]
            self.assertEqual(len(list(document.element.body.iter(qn("a:blip")))), 3,
                             "all nested/list/minipage image references should be written")
            self.assertEqual(len(image_rels), 1,
                             "identical tiny images may share one package relationship")
            self.assertEqual({entry[2] for entry in math_batch}, {"z", "x", "y"})
            docx_text = " ".join(document._element.body.xpath(".//w:t/text()"))
            self.assertIn("list item", docx_text)
            self.assertIn("minipage text", docx_text)

            list_paragraphs = [
                paragraph for table_element in document.element.body.iter(qn("w:tbl"))
                for paragraph in table_element.iter(qn("w:p"))
                if "list item" in "".join(node.text or "" for node in paragraph.iter(qn("w:t")))
            ]
            self.assertEqual(len(list_paragraphs), 1)


if __name__ == "__main__":
    unittest.main()
