"""Grouped regressions for TeX table/line spacing metadata and rendering."""
from __future__ import annotations

import unittest

from doctree.read.tex import BadSource, read_field, read_tex_file
from doctree.read.tex_presentation import UnsupportedPresentation
from doctree.schema import validate
from doctree.write.html import block_html
from doctree.write.tex import doc_to_tex
from docx import Document
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.shared import Pt
from doctree.write.docx import add_blocks
from doctree.write.docx import add_inline
from doctree.spacing import spacing_length_points, table_horizontal_padding, table_row_gaps, vertical_spacing_points
from lxml import html as html_parser


NORMAL = {"name": "normalsize", "profile": "examforge-article12-v1"}
SMALL = {"name": "small", "profile": "examforge-article12-v1"}
FOOTNOTE = {"name": "footnotesize", "profile": "examforge-article12-v1"}


def walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)


def nodes(value, kind):
    return [node for node in walk(value) if node.get("type") == kind]


class TexSpacingTests(unittest.TestCase):
    def test_positive_hard_break_gap_is_scoped_to_that_boundary_in_html_and_docx(self):
        source = r"Before {\footnotesize A\\[1em]B\\[0pt]C} after"
        original, _ = read_field(source)
        breaks = nodes(original, "hard_break")
        self.assertEqual([node["spacing_after"]["tex"] for node in breaks], ["1em", "0pt"])
        self.assertEqual([node["spacing_after"]["font_size"] for node in breaks], [FOOTNOTE, FOOTNOTE])
        before = repr(original)

        markup = block_html(original["content"], figures={})
        dom = html_parser.fragment_fromstring(markup)
        gaps = dom.xpath('.//span[contains(concat(" ", normalize-space(@class), " "), " doc-line-gap ")]')
        self.assertEqual(len(gaps), 1, "zero spacing must not create a second visual gap")
        self.assertIn("height:10pt", gaps[0].get("style"))
        self.assertEqual("".join(dom.itertext()).replace("\n", ""), "Before ABC after")

        document = Document()
        normal = document.styles["Normal"]
        normal.paragraph_format.space_after = Pt(6)
        normal.paragraph_format.space_before = Pt(4)
        add_blocks(document, original["content"], figures={})
        paragraphs = document.paragraphs
        self.assertEqual([paragraph.text for paragraph in paragraphs], ["Before A", "B", "C after"])
        self.assertAlmostEqual(paragraphs[0].paragraph_format.space_after.pt, 16.0, delta=0.05)
        self.assertAlmostEqual(paragraphs[1].paragraph_format.space_before.pt, 0.0, delta=0.05)
        self.assertIn(paragraphs[1].paragraph_format.space_after, (None, 0))
        self.assertIn(paragraphs[2].paragraph_format.space_after, (None, 0))
        self.assertEqual(repr(original), before, "rendering must not mutate retained TreeDoc spacing metadata")

        # contextualSpacing changes both neighboring boundaries. Reject it
        # explicitly instead of clearing the flag and altering later spacing;
        # the attempted operation must leave neither a partial paragraph nor
        # mutations to the paragraph before the break.
        contextual_document = Document()
        contextual_normal = contextual_document.styles["Normal"]
        contextual_normal.paragraph_format.space_after = Pt(10)
        contextual_ppr = contextual_normal._element.get_or_add_pPr()
        contextual_flag = OxmlElement("w:contextualSpacing")
        contextual_flag.set(qn("w:val"), "1")
        contextual_ppr.append(contextual_flag)
        prior = contextual_document.add_paragraph("Before")
        prior_xml = prior._p.xml
        with self.assertRaisesRegex(UnsupportedPresentation, "contextualSpacing"):
            add_inline(prior, [breaks[0]], figures={}, host=contextual_document)
        self.assertEqual(len(contextual_document.paragraphs), 1)
        self.assertEqual(contextual_document.paragraphs[0]._p.xml, prior_xml)

        # A positive gap cannot be represented by a bare inline break when the
        # writer has no paragraph host. It must fail rather than lose spacing.
        inline = Document().add_paragraph()
        with self.assertRaisesRegex(UnsupportedPresentation, "ngữ cảnh đoạn văn"):
            add_inline(inline, [breaks[0]], figures={}, host=None)

    def test_row_gaps_add_bottom_padding_to_each_row_including_final_row(self):
        source = r"\begin{tabular}{cc}A & B \\[2pt] C & D \\[3em]\end{tabular}"
        document_tree, _ = read_field(source)
        table_node = nodes(document_tree, "table")[0]
        gaps = table_row_gaps(table_node)
        self.assertEqual(gaps, [2 * 72 / 72.27, 36.0])
        self.assertEqual(len(table_node["tex_spacing"]["row_gaps"]), len(table_node["rows"]))

        markup = block_html(document_tree["content"], figures={})
        dom = html_parser.fragment_fromstring(markup)
        # fragment_fromstring may return the table itself as the root; .// does
        # not include that root, so select rows/cells relative to either case.
        cells = dom.xpath(".//tr/td")
        self.assertEqual(len(cells), 4)
        for cell in cells[:2]:
            self.assertRegex(cell.get("style", ""), r"padding-bottom:calc\(var\(--doc-cell-padding-bottom, 4px\) \+ 1\.99\d*pt\)")
        for cell in cells[2:]:
            self.assertIn("padding-bottom:calc(var(--doc-cell-padding-bottom, 4px) + 36pt)", cell.get("style", ""))

        word = Document()
        add_blocks(word, document_tree["content"], figures={})
        rendered = word.tables[0]
        for cell in rendered.rows[0].cells:
            margins = cell._tc.tcPr.find(qn("w:tcMar"))
            self.assertEqual(int(margins.find(qn("w:bottom")).get(qn("w:w"))), 40)
        for cell in rendered.rows[1].cells:
            margins = cell._tc.tcPr.find(qn("w:tcMar"))
            self.assertEqual(int(margins.find(qn("w:bottom")).get(qn("w:w"))), 720)

        # A cell whose rowspan ends at the final row boundary receives that
        # boundary once; a cell starting on that row receives it as well.
        ending_rowspan = {"type": "table", "rows": [
            [{"rowspan": 2, "content": [{"type": "text", "text": "span"}]},
             {"content": [{"type": "text", "text": "row one"}]}],
            [{"content": [{"type": "text", "text": "row two"}]}],
        ], "tex_spacing": {"tabcolsep": {"tex": "6pt", "font_size": NORMAL},
                            "column_separators": [None, None, None],
                            "row_gaps": [None, {"tex": "2pt", "font_size": NORMAL}]}}
        rowspan_document = Document()
        add_blocks(rowspan_document, [ending_rowspan], figures={})
        merged = rowspan_document.tables[0].cell(0, 0)
        merged_margin = merged._tc.tcPr.find(qn("w:tcMar"))
        self.assertEqual(int(merged_margin.find(qn("w:bottom")).get(qn("w:w"))), 40)

        rowspan = {"type": "table", "rows": [
            [{"rowspan": 2, "content": [{"type": "text", "text": "span"}]},
             {"content": [{"type": "text", "text": "row one"}]}],
            [{"content": [{"type": "text", "text": "row two"}]}],
        ], "tex_spacing": {"tabcolsep": {"tex": "6pt", "font_size": NORMAL},
                            "column_separators": [None, None, None],
                            "row_gaps": [{"tex": "2pt", "font_size": NORMAL}, None]}}
        with self.assertRaisesRegex(UnsupportedPresentation, "rowspan"):
            table_row_gaps(rowspan)

    def test_vertical_spacing_rejects_negative_and_nonzero_ex_without_guessing(self):
        for raw in ("-1pt", "0.5ex"):
            with self.subTest(raw=raw):
                with self.assertRaises(UnsupportedPresentation):
                    vertical_spacing_points({"tex": raw, "font_size": NORMAL})
        self.assertEqual(vertical_spacing_points({"tex": "0ex", "font_size": NORMAL}), 0)

    def test_scoped_tabcolsep_at_overrides_nested_rows_and_multicolumn_edges_are_retained(self):
        source = (
            r"{\small\setlength{\tabcolsep}{4.5pt}"
            r"\begin{tabular}{@{}l@{\hspace{2pt}}c@{}}"
            r"A & \multicolumn{1}{@{\hspace{-1pt}}c@{\hspace{3pt}}}{B} \\[-0.5ex]"
            r"\begin{tabular}{@{}c@{}}N \\[-0.2ex] M\end{tabular} & D \\"
            r"\end{tabular}}"
            r"\begin{tabular}{cc}plain & table \\\end{tabular}"
        )
        document, _ = read_field(source)
        tables = nodes(document, "table")
        self.assertEqual(len(tables), 3, "outer table, nested table, and following legacy table")

        outer = tables[0]
        self.assertEqual(outer["tex_spacing"]["tabcolsep"], {
            "tex": "4.5pt", "font_size": SMALL,
        })
        self.assertEqual(len(outer["tex_spacing"]["column_separators"]), 3)
        self.assertEqual([s and s["tex"] for s in outer["tex_spacing"]["column_separators"]], ["0pt", "2pt", "0pt"])
        self.assertEqual(len(outer["tex_spacing"]["row_gaps"]), len(outer["rows"]))
        self.assertEqual(outer["tex_spacing"]["row_gaps"][0], {
            "tex": "-0.5ex", "font_size": SMALL,
        })
        self.assertIsNone(outer["tex_spacing"]["row_gaps"][1])
        multicolumn = outer["rows"][0][1]
        self.assertEqual(multicolumn["tex_spacing"], {
            "left": {"tex": "-1pt", "font_size": SMALL},
            "right": {"tex": "3pt", "font_size": SMALL},
        })

        nested = next(table for table in tables if table is not outer and table.get("tex_spacing"))
        self.assertEqual(nested["tex_spacing"]["column_separators"], [
            {"tex": "0pt", "font_size": SMALL},
            {"tex": "0pt", "font_size": SMALL},
        ])
        self.assertEqual(tables[-1].get("tex_spacing"), None,
                         "a later table must not inherit a grouped tabcolsep or @ override")
        self.assertEqual(validate(document), [])

    def test_hard_break_keeps_signed_spacing_and_size_snapshot_and_roundtrips_as_tex(self):
        source = r"Before {\footnotesize A\\[-0.5ex]B\\[1em]C} after"
        document, _ = read_field(source)
        breaks = nodes(document, "hard_break")
        self.assertEqual([node["spacing_after"] for node in breaks], [
            {"tex": "-0.5ex", "font_size": FOOTNOTE},
            {"tex": "1em", "font_size": FOOTNOTE},
        ])
        self.assertEqual(validate(document), [])

        emitted = doc_to_tex(document)
        reparsed, _ = read_field(emitted)
        self.assertEqual(nodes(reparsed, "hard_break"), breaks)
        self.assertEqual("".join(node.get("text", "") for node in nodes(reparsed, "text")),
                         "Before ABC after")

    def test_metadata_schema_rejects_bad_dimensions_and_misaligned_arrays(self):
        good, _ = read_field(r"\begin{tabular}{cc}A & B \\[-1pt] C & D \\\end{tabular}")
        table = nodes(good, "table")[0]
        bad_cases = []

        wrong_separators = {**table, "tex_spacing": {
            "tabcolsep": {"tex": "4pt", "font_size": NORMAL},
            "column_separators": [], "row_gaps": [None, None],
        }}
        bad_cases.append({"type": "doc", "content": [wrong_separators]})

        wrong_rows = {**table, "tex_spacing": {
            "tabcolsep": {"tex": "4pt", "font_size": NORMAL},
            "column_separators": [None, None, None], "row_gaps": [None],
        }}
        bad_cases.append({"type": "doc", "content": [wrong_rows]})

        invalid_length = {**table, "tex_spacing": {
            "tabcolsep": {"tex": "\\linewidth", "font_size": NORMAL},
            "column_separators": [None, None, None], "row_gaps": [None, None],
        }}
        bad_cases.append({"type": "doc", "content": [invalid_length]})

        invalid_font = {**table, "tex_spacing": {
            "tabcolsep": {"tex": "4pt", "font_size": {"name": "tiny", "profile": "unknown"}},
            "column_separators": [None, None, None], "row_gaps": [None, None],
        }}
        bad_cases.append({"type": "doc", "content": [invalid_font]})

        for document in bad_cases:
            with self.subTest(document=document):
                self.assertTrue(validate(document), "invalid spacing metadata must fail schema validation")
        with self.assertRaises(ValueError):
            doc_to_tex({"type": "doc", "content": [{**table, "tex_spacing": None}]})

    def test_unsupported_at_syntax_and_global_preamble_spacing_are_not_silently_discarded(self):
        unsupported_specs = (
            r"\begin{tabular}{@{\foo}c}A\\\end{tabular}",
            r"\begin{tabular}{!{\hspace{2pt}}c}A\\\end{tabular}",
            r"\begin{tabular}{l@{\hspace{2pt}}@{\hspace{3pt}}c}A&B\\\end{tabular}",
            r"\begin{tabular}{*{2}{@{\hspace{1pt}}c@{\hspace{2pt}}}}A&B\\\end{tabular}",
            r"\opaque{\setlength{\tabcolsep}{4pt}\begin{tabular}{c}A\\\end{tabular}}",
        )
        for source in unsupported_specs:
            with self.subTest(source=source):
                with self.assertRaises((BadSource, UnsupportedPresentation)):
                    read_field(source)

        with self.assertRaisesRegex(UnsupportedPresentation, "tabcolsep|spacing|preamble|ngoài"):
            read_tex_file(
                r"\documentclass{article}\setlength{\tabcolsep}{4pt}"
                r"\begin{document}\begin{ex}Text\end{ex}\end{document}"
            )

    def test_horizontal_length_conversion_and_font_relative_limits(self):
        # TeX pt is 1/72.27in; CSS/Word pt is 1/72in. bp is already 1/72in.
        self.assertAlmostEqual(spacing_length_points({"tex": "4.5pt", "font_size": NORMAL}),
                               4.5 * 72 / 72.27)
        self.assertAlmostEqual(spacing_length_points({"tex": "4.5bp", "font_size": NORMAL}), 4.5)
        self.assertAlmostEqual(spacing_length_points({"tex": "1cm", "font_size": NORMAL}), 72 / 2.54)
        self.assertAlmostEqual(spacing_length_points({"tex": "2mm", "font_size": NORMAL}), 72 * 0.2 / 2.54)
        self.assertAlmostEqual(spacing_length_points({"tex": "0.5em", "font_size": SMALL}), 5.5)
        self.assertEqual(spacing_length_points({"tex": "0ex", "font_size": NORMAL}), 0)
        with self.assertRaises(UnsupportedPresentation):
            spacing_length_points({"tex": "0.5ex", "font_size": NORMAL})

    def test_table_padding_obeys_outer_and_intercolumn_separator_ownership(self):
        sep = {"tex": "4.5pt", "font_size": NORMAL}
        zero = {"tex": "0pt", "font_size": NORMAL}
        expected_sep = 4.5 * 72 / 72.27
        table = {
            "type": "table",
            "tex_spacing": {"tabcolsep": sep, "column_separators": [zero, None, zero], "row_gaps": [None]},
            "rows": [[
                {"content": [{"type": "text", "text": "A"}]},
                {"content": [{"type": "text", "text": "B"}]},
            ]],
        }
        # @{} on the outside removes only the two outer paddings. The regular
        # inner gap remains one tabcolsep on each adjoining cell.
        self.assertEqual(table_horizontal_padding(table), {
            (0, 0): (0, expected_sep), (0, 1): (expected_sep, 0),
        })

        # l@{\\hspace{2pt}}l assigns replacement glue to the preceding
        # column's right edge and clears the following column's left edge.
        table["tex_spacing"]["column_separators"] = [None, {"tex": "2pt", "font_size": NORMAL}, None]
        self.assertEqual(table_horizontal_padding(table), {
            (0, 0): (expected_sep, 2 * 72 / 72.27), (0, 1): (0, expected_sep),
        })

    def test_multicolumn_edge_override_keeps_neighbor_column_padding_and_spans(self):
        parsed, _ = read_field(
            r"{\setlength{\tabcolsep}{4.5pt}\begin{tabular}{llll}"
            r"A & \multicolumn{1}{@{}l}{B} & \multicolumn{2}{c}{C}\\\end{tabular}}"
        )
        parsed_table = nodes(parsed, "table")[0]
        parsed_padding = table_horizontal_padding(parsed_table)
        expected_sep = 4.5 * 72 / 72.27
        self.assertEqual(parsed_padding[(0, 0)], (expected_sep, expected_sep))
        self.assertEqual(parsed_padding[(0, 1)], (0, expected_sep))
        self.assertEqual(parsed_padding[(0, 2)], (expected_sep, expected_sep))

        sep = {"tex": "4.5pt", "font_size": NORMAL}
        table = {
            "type": "table",
            "tex_spacing": {"tabcolsep": sep, "column_separators": [None, None, None, None, None], "row_gaps": [None]},
            "rows": [[
                {"content": [{"type": "text", "text": "A"}]},
                {"content": [{"type": "text", "text": "B"}], "tex_spacing": {"left": {"tex": "0pt", "font_size": NORMAL}}},
                {"content": [{"type": "text", "text": "C"}], "colspan": 2},
            ]],
        }
        padding = table_horizontal_padding(table)
        # A remains responsible for its right tabcolsep when B uses @{} on its
        # left. A colspan consumes the internal boundary and must not create
        # spurious padding there.
        self.assertEqual(padding[(0, 0)], (expected_sep, expected_sep))
        self.assertEqual(padding[(0, 1)], (0, expected_sep))
        self.assertEqual(padding[(0, 2)], (expected_sep, expected_sep))

        table["rows"][0][1]["tex_spacing"] = {"left": {"tex": "-1pt", "font_size": NORMAL}}
        with self.assertRaises(UnsupportedPresentation):
            table_horizontal_padding(table)

    def test_html_and_docx_render_horizontal_padding_but_keep_vertical_spacing_guarded(self):
        spaced, _ = read_field(
            r"{\setlength{\tabcolsep}{4.5pt}\begin{tabular}{@{}cc@{}}A&B\\\end{tabular}}"
        )
        html = block_html(spaced["content"], figures={})
        self.assertRegex(html, r"<td[^>]*padding-left:\s*0(?:\.0+)?pt")
        self.assertRegex(html, r"<td[^>]*padding-right:\s*0(?:\.0+)?pt")
        self.assertEqual(html.count("padding-left:"), 2)
        self.assertEqual(html.count("padding-right:"), 2)
        self.assertRegex(html, r"padding-right:\s*4\.48\d*pt")
        self.assertRegex(html, r"padding-left:\s*4\.48\d*pt")

        document = Document()
        add_blocks(document, spaced["content"], figures={})
        first_margins = document.tables[0].cell(0, 0)._tc.tcPr.find(qn("w:tcMar"))
        second_margins = document.tables[0].cell(0, 1)._tc.tcPr.find(qn("w:tcMar"))
        self.assertIsNotNone(first_margins)
        self.assertIsNotNone(second_margins)
        self.assertEqual([child.tag.rsplit("}", 1)[-1] for child in first_margins],
                         ["left", "start", "right", "end"])
        self.assertEqual(int(first_margins.find(qn("w:left")).get(qn("w:w"))), 0)
        self.assertEqual(int(first_margins.find(qn("w:right")).get(qn("w:w"))), 90)
        self.assertEqual(int(second_margins.find(qn("w:left")).get(qn("w:w"))), 90)
        self.assertEqual(int(second_margins.find(qn("w:right")).get(qn("w:w"))), 0)

        nested_table = {
            "type": "table",
            "tex_spacing": {"tabcolsep": {"tex": "4.5pt", "font_size": NORMAL},
                            "column_separators": [None, None, None], "row_gaps": [None]},
            "rows": [[{"content": [{"type": "text", "text": "nested A"}]},
                      {"content": [{"type": "text", "text": "nested B"}]}]],
        }
        nested_document = Document()
        add_blocks(nested_document, [{"type": "table", "rows": [[{"content": [nested_table]}]]}], figures={})
        nested_word_table = nested_document.tables[0].cell(0, 0).tables[0]
        nested_margins = nested_word_table.cell(0, 0)._tc.tcPr.find(qn("w:tcMar"))
        self.assertEqual(int(nested_margins.find(qn("w:left")).get(qn("w:w"))), 90)
        self.assertEqual(int(nested_margins.find(qn("w:right")).get(qn("w:w"))), 90)

        vertical, _ = read_field(r"\begin{tabular}{c}A\\[1ex]B\end{tabular}")
        with self.assertRaises(UnsupportedPresentation):
            block_html(vertical["content"], figures={})
        with self.assertRaises(UnsupportedPresentation):
            add_blocks(Document(), vertical["content"], figures={})

        legacy, _ = read_field(r"\begin{tabular}{cc}A & B \\\end{tabular}")
        self.assertNotIn("tex_spacing", nodes(legacy, "table")[0])
        html = block_html(legacy["content"], figures={})
        self.assertIn("<table", html)
        document = Document()
        add_blocks(document, legacy["content"], figures={})
        self.assertIsNone(document.tables[0].cell(0, 0)._tc.tcPr.find(qn("w:tcMar")))
        self.assertEqual(validate(legacy), [])


if __name__ == "__main__":
    unittest.main()
