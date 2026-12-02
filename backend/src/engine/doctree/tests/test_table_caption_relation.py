"""Contract tests for explicit LaTeX table-caption relations."""
from __future__ import annotations

import unittest
import io
import zipfile
import copy

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from lxml import etree

from doctree.read.tex import BadSource, read_field
from doctree.read.tex_presentation import UnsupportedPresentation
from doctree.schema import validate
from doctree.table_captions import TABLE_CAPTION_RELATION, validate_table_caption
from doctree.write.docx import add_blocks
from doctree.write.html import block_html
from doctree.write.tex import block_tex
from doctree.write import table_reflow
from exporters.latex_exporter import get_raw_latex


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
V = "urn:schemas-microsoft-com:vml"
O = "urn:schemas-microsoft-com:office:office"
NS = {"w": W, "v": V, "o": O}


def columns(doc):
    return [node for node in doc["content"] if node.get("type") == "columns"]


def column(doc):
    groups = columns(doc)
    if len(groups) != 1 or len(groups[0]["columns"]) != 1:
        raise AssertionError("expected one minipage column")
    return groups[0]["columns"][0]


def sample_table():
    return {
        "type": "table", "borders": "grid", "column_widths": [r"1cm", r"2cm"],
        "rows": [
            [{"content": [{"type": "text", "text": "Lần đo"}]},
             {"content": [{"type": "text", "text": "Giá trị"}]}],
            [{"content": [{"type": "text", "text": "1"}]},
             {"content": [{"type": "text", "text": "22,5"}]}],
        ],
    }


def sample_column(relation=True, align="right"):
    value = {
        "width": 0.5, "valign": "top", "minipage": {"width": r".5\linewidth"},
        "content": [sample_table(), {"type": "paragraph", "align": align, "content": [
            {"type": "text", "text": "Bảng. Kết quả", "font_size": {
                "name": "footnotesize", "profile": "examforge-article12-v1",
            }},
        ]}],
    }
    if relation:
        value["table_caption"] = dict(TABLE_CAPTION_RELATION)
    return value


class TableCaptionRelationTests(unittest.TestCase):
    def test_explicit_captionof_star_parses_and_round_trips_with_font_scope(self):
        source = (
            r"\begin{minipage}[t]{.5\linewidth}" "\n"
            r"\begin{tabular}{|c|c|} \hline Lần đo & Giá trị \\ \hline 1 & 22,5 \\ \hline \end{tabular}" "\n"
            r"\captionof*{table}{{\footnotesize\textbf{Bảng. Kết quả}}}" "\n"
            r"\end{minipage}"
        )
        original, _ = read_field(source)
        parsed = column(original)
        self.assertEqual(parsed.get("table_caption"), TABLE_CAPTION_RELATION)
        self.assertTrue(validate_table_caption(parsed))
        self.assertEqual(len(parsed["content"]), 2)
        self.assertEqual(parsed["content"][0]["type"], "table")
        self.assertEqual(parsed["content"][1]["type"], "paragraph")
        caption = parsed["content"][1]["content"]
        self.assertTrue(any(node.get("text") == "Bảng. Kết quả" for node in caption))
        self.assertTrue(any("bold" in node.get("marks", []) for node in caption if node.get("type") == "text"))
        self.assertTrue(any(node.get("font_size", {}).get("name") == "footnotesize" for node in caption))

        emitted = block_tex(original["content"], figures={})
        self.assertIn(r"\captionof*{table}{", emitted)
        recovered, _ = read_field(emitted)
        self.assertEqual(column(recovered).get("table_caption"), TABLE_CAPTION_RELATION)
        self.assertEqual(column(recovered)["content"], parsed["content"])
        self.assertEqual(validate(original), [])
        self.assertEqual(validate(recovered), [])

    def test_caption_paragraph_alignment_round_trips_center_right_and_explicit_left(self):
        for declaration, expected in ((r"\centering", "center"), (r"\raggedleft", "right"), (r"\raggedright", "left")):
            source = (
                r"\begin{minipage}{.5\linewidth}" "\n"
                r"\begin{tabular}{c}1\\\end{tabular}" "\n"
                + r"\captionof*{table}{" + declaration + " Caption text}" + "\n"
                + r"\end{minipage}"
            )
            with self.subTest(declaration=declaration):
                original, _ = read_field(source)
                self.assertEqual(column(original)["content"][1].get("align"), expected)
                emitted = block_tex(original["content"], figures={})
                recovered, _ = read_field(emitted)
                self.assertEqual(column(recovered)["content"][1].get("align"), expected)

    def test_caption_alignment_round_trips_without_mutating_ast_or_neighbor_column(self):
        """Explicit justify survives TeX round-trip while omitted align stays omitted."""
        for align in ("left", "center", "right", "justify", None):
            current = sample_column(align=align)
            current["align"] = "center"
            if align is None:
                current["content"][1].pop("align")
            # Exercise nested table + math beside a bold, sized Vietnamese caption.
            current["content"][0]["rows"][0][0]["content"] = [{
                "type": "table", "borders": "none", "column_widths": ["1cm"],
                "rows": [[{"content": [{"type": "text", "text": "Nhiệt độ"}]}],
                         [{"content": [{"type": "math", "tex": r"{}^\circ C"}]}]],
            }]
            current["content"][1]["content"][0]["text"] = "Bảng. Nhiệt độ nước"
            current["content"][1]["content"][0]["marks"] = ["bold"]
            neighbor = {
                "width": 0.5, "align": "left", "valign": "top",
                "minipage": {"width": r".5\linewidth"},
                "content": [{"type": "paragraph", "content": [
                    {"type": "text", "text": "Nội dung cột bên cạnh"},
                ]}],
            }
            doc = {"type": "doc", "content": [{"type": "columns", "columns": [current, neighbor]}]}
            before = copy.deepcopy(doc)

            with self.subTest(align=align):
                emitted = block_tex(doc["content"], figures={})
                expected_setup = {
                    "left": r"\captionsetup{justification=raggedright,singlelinecheck=false}",
                    "center": r"\captionsetup{justification=centering,singlelinecheck=false}",
                    "right": r"\captionsetup{justification=raggedleft,singlelinecheck=false}",
                    "justify": r"\captionsetup{justification=justified,singlelinecheck=false}",
                    None: None,
                }[align]
                if expected_setup is None:
                    self.assertNotIn(r"\captionsetup{", emitted)
                    self.assertNotIn("singlelinecheck", emitted)
                else:
                    self.assertEqual(emitted.count(expected_setup), 1)
                    self.assertLess(emitted.index(expected_setup), emitted.index(r"\captionof*{table}{"))
                self.assertIn(r"\captionof*{table}{", emitted)
                recovered, _ = read_field(emitted)
                recovered_columns = recovered["content"][0]["columns"]
                self.assertEqual(recovered_columns[0]["content"][1].get("align"), align)
                self.assertEqual(recovered_columns[0]["content"][1], current["content"][1])
                self.assertEqual(recovered_columns[0]["align"], "center")
                self.assertEqual(recovered_columns[0]["minipage"]["width"], r".5\linewidth")
                self.assertEqual(recovered_columns[0]["width"], 0.5)
                recovered_table = recovered_columns[0]["content"][0]
                nested_header = recovered_table["rows"][0][0]["content"][0]
                self.assertEqual(nested_header["rows"][0][0]["content"][0]["text"], "Nhiệt độ")
                self.assertEqual(nested_header["rows"][1][0]["content"][0]["tex"], r"{}^\circ C")
                self.assertEqual(recovered_table["column_widths"], ["1cm", "2cm"])
                self.assertEqual(recovered_columns[1]["content"][0]["content"][0]["text"],
                                 "Nội dung cột bên cạnh")
                self.assertEqual(doc, before)
                self.assertEqual(validate(doc), [])
                self.assertEqual(validate(recovered), [])

                if align == "justify":
                    # Ensure a directive remains parseable inside an inherited
                    # font scope and does not become visible caption text.
                    scoped, _ = read_field(r"{\footnotesize " + emitted + "}")
                    scoped_caption = scoped["content"][0]["columns"][0]["content"][1]
                    self.assertEqual(scoped_caption.get("align"), "justify")
                    self.assertNotIn("captionsetup", str(scoped_caption))

    def test_short_and_multiline_explicit_captions_get_local_singleline_policy(self):
        setup = r"\captionsetup{justification=justified,singlelinecheck=false}"
        for text in ("Ngắn", "Caption dài có nhiều từ để kiểm tra cách xuống dòng trong cột minipage."):
            current = sample_column(align="justify")
            current["content"][1]["content"] = [{"type": "text", "text": text}]
            neighbor = {
                "width": 0.5, "align": "left", "valign": "top",
                "minipage": {"width": r".5\linewidth"},
                "content": [{"type": "paragraph", "content": [
                    {"type": "text", "text": "Cột bên cạnh"},
                ]}],
            }
            nodes = [{"type": "columns", "columns": [current, neighbor]}]
            with self.subTest(text=text):
                emitted = block_tex(nodes, figures={})
                self.assertEqual(emitted.count(setup), 1)
                setup_at = emitted.index(setup)
                caption_at = emitted.index(r"\captionof*{table}{")
                self.assertLess(setup_at, caption_at)
                self.assertLess(caption_at - setup_at, 100)
                self.assertIn("Cột bên cạnh", emitted)
                recovered, _ = read_field(emitted)
                columns = recovered["content"][0]["columns"]
                self.assertEqual(columns[0]["content"][1]["align"], "justify")
                self.assertEqual(columns[1]["content"][0]["content"][0]["text"], "Cột bên cạnh")

    def test_caption_setup_accepts_option_order_and_previous_justify_form(self):
        for setup, expected in (
            (r"\captionsetup{singlelinecheck=false,justification=centering}", "center"),
            (r"\captionsetup{justification=justified}", "justify"),
        ):
            source = (
                r"\begin{minipage}{.5\linewidth}" "\n"
                r"\begin{tabular}{c}1\\\end{tabular}" "\n"
                + setup + "\n"
                + r"\captionof*{table}{Caption}" "\n"
                + r"\end{minipage}"
            )
            with self.subTest(setup=setup):
                recovered, _ = read_field(source)
                self.assertEqual(column(recovered)["content"][1].get("align"), expected)

    def test_legacy_table_then_prose_does_not_infer_relation_and_html_is_unchanged(self):
        source = (
            r"\begin{minipage}{.5\linewidth}" "\n"
            r"\begin{tabular}{c}1\\\end{tabular}" "\n"
            "Đây là đoạn văn xuôi độc lập." "\n"
            r"\end{minipage}"
        )
        parsed, _ = read_field(source)
        parsed_column = column(parsed)
        self.assertNotIn("table_caption", parsed_column)
        self.assertFalse(validate_table_caption(parsed_column))
        self.assertEqual(len(parsed_column["content"]), 2)

        explicit = {**parsed_column, "table_caption": dict(TABLE_CAPTION_RELATION)}
        before = block_html([{"type": "columns", "columns": [parsed_column]}], figures={})
        after = block_html([{"type": "columns", "columns": [explicit]}], figures={})
        self.assertEqual(after, before)

    def test_only_supported_syntax_and_exact_caption_profile_are_accepted(self):
        prefixes = [
            r"\captionof{table}{Bảng. X}",
            r"\captionof*{figure}{Bảng. X}",
            r"\captionof*{table}{Bảng. X} extra prose",
            r"\captionof*{table}{",
            r"\captionof*{table}{A}\captionof*{table}{B}",
        ]
        for caption in prefixes:
            source = (r"\begin{minipage}{.5\linewidth}" "\n"
                      r"\begin{tabular}{c}1\\\end{tabular}" "\n" + caption + "\n"
                      r"\end{minipage}")
            with self.subTest(caption=caption), self.assertRaises(BadSource):
                read_field(source)

        for source in (
            r"\captionof*{table}{outside minipage}",
            r"\begin{minipage}{.5\linewidth}\captionof*{table}{caption only}\end{minipage}",
        ):
            with self.subTest(source=source), self.assertRaises(BadSource):
                read_field(source)

        invalid_setup_cases = (
            r"\captionsetup{singlelinecheck=false}\captionof*{table}{Caption}",
            r"\captionsetup{justification=justified}\captionsetup{justification=justified,singlelinecheck=false}\captionof*{table}{Caption}",
            r"\captionsetup{justification=justified,singlelinecheck=true}\captionof*{table}{Caption}",
            r"\captionsetup{justification=justified,margin=2pt,singlelinecheck=false}\captionof*{table}{Caption}",
            r"\captionsetup{justification=justified,singlelinecheck=false}\captionof*{table}{\raggedright Caption}",
            r"\captionsetup{justification=justified,singlelinecheck=false} prose \captionof*{table}{Caption}",
        )
        for caption in invalid_setup_cases:
            source = (r"\begin{minipage}{.5\linewidth}" "\n"
                      r"\begin{tabular}{c}1\\\end{tabular}" "\n" + caption + "\n"
                      r"\end{minipage}")
            with self.subTest(caption=caption), self.assertRaises(BadSource):
                read_field(source)

        with self.assertRaises(BadSource):
            read_field(r"\captionsetup{justification=justified} prose")

    def test_schema_rejects_unknown_malformed_or_structurally_stale_relations(self):
        valid = {"type": "doc", "content": [{"type": "columns", "columns": [sample_column()]}]}
        self.assertEqual(validate(valid), [])
        for relation in (
            {"version": 2, "source": "captionof*"},
            {"version": 1, "source": "captionof*", "extra": True},
            {"version": True, "source": "captionof*"},
            "captionof*",
        ):
            bad = {"type": "doc", "content": [{"type": "columns", "columns": [{
                **sample_column(), "table_caption": relation,
            }]}]}
            with self.subTest(relation=relation):
                self.assertTrue(validate(bad))

        for content in (
            [sample_table()],
            [sample_column()["content"][1], sample_table()],
            [sample_table(), {"type": "paragraph", "content": [{"type": "math", "tex": "x=1"}]}],
            [sample_table(), {"type": "paragraph", "content": [{"type": "text", "text": " "}]}],
            [sample_table(), sample_column()["content"][1], sample_column()["content"][1]],
        ):
            bad = {"type": "doc", "content": [{"type": "columns", "columns": [{
                **sample_column(), "content": content,
            }]}]}
            self.assertTrue(validate(bad), content)

        no_minipage = {"type": "doc", "content": [{"type": "columns", "columns": [{
            **sample_column(), "minipage": None,
        }]}]}
        self.assertTrue(validate(no_minipage))

    def test_docx_wraps_caption_at_parent_width_without_changing_data_table(self):
        node = {"type": "columns", "columns": [sample_column()]}
        doc = Document()
        add_blocks(doc, [node], figures={})
        outer = doc.tables[0]
        outer_cell = outer.cell(0, 0)
        wrapper_tables = outer_cell.tables
        self.assertEqual(len(wrapper_tables), 1)
        wrapper = wrapper_tables[0]
        self.assertEqual(len(wrapper.rows), 2)
        self.assertEqual(wrapper.cell(0, 0).tables[0].cell(0, 0).text, "Lần đo")
        data = wrapper.cell(0, 0).tables[0]
        data_grid = [int(item.get(qn("w:w"))) for item in data._tbl.tblGrid.findall(qn("w:gridCol"))]
        self.assertEqual(len(data_grid), 2)
        self.assertEqual(wrapper.cell(1, 0).text, "Bảng. Kết quả")
        self.assertEqual(wrapper.cell(1, 0).paragraphs[0].alignment, 2)  # WD_ALIGN_PARAGRAPH.RIGHT
        wrapper_width = int(wrapper._tbl.tblPr.find(qn("w:tblW")).get(qn("w:w")))
        self.assertGreater(wrapper_width, sum(data_grid))
        self.assertEqual(len(data.rows), 2)
        layout_plans = getattr(doc._part, "_examforge_table_layouts")
        wrapper_plan = next(plan for table_xml, plan in layout_plans if table_xml is wrapper._tbl)
        self.assertEqual(wrapper_plan["widths"], [1])
        self.assertEqual(wrapper_plan["available"], wrapper_width)

    def test_docx_caption_alignment_maps_supported_values_and_reopens_cleanly(self):
        expected = {"left": "left", "center": "center", "right": "right", "justify": "both"}
        reopened_expected = {
            "left": WD_ALIGN_PARAGRAPH.LEFT,
            "center": WD_ALIGN_PARAGRAPH.CENTER,
            "right": WD_ALIGN_PARAGRAPH.RIGHT,
            "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
        }
        for alignment, jc_value in expected.items():
            with self.subTest(alignment=alignment):
                source_column = sample_column(align=alignment)
                original_column = copy.deepcopy(source_column)
                doc = Document()
                add_blocks(doc, [{"type": "columns", "columns": [source_column]}], figures={})

                wrapper = doc.tables[0].cell(0, 0).tables[0]
                caption_p = wrapper.cell(1, 0).paragraphs[0]
                self.assertEqual(caption_p._p.pPr.find(qn("w:jc")).get(qn("w:val")), jc_value)
                self.assertEqual(source_column, original_column, "writer must not mutate the source AST")
                data_table = wrapper.cell(0, 0).tables[0]
                data_grid = [int(item.get(qn("w:w"))) for item in data_table._tbl.tblGrid.findall(qn("w:gridCol"))]
                self.assertEqual(len(data_grid), 2)
                self.assertGreater(
                    sum(int(item.get(qn("w:w"))) for item in wrapper._tbl.tblGrid.findall(qn("w:gridCol"))),
                    sum(data_grid),
                )
                self.assertFalse(caption_p.runs[0].bold)
                self.assertEqual(caption_p.runs[0].font.size.pt, 10)

                stream = io.BytesIO()
                doc.save(stream)
                reopened = Document(io.BytesIO(stream.getvalue()))
                reopened_caption = reopened.tables[0].cell(0, 0).tables[0].cell(1, 0).paragraphs[0]
                self.assertEqual(reopened_caption._p.pPr.find(qn("w:jc")).get(qn("w:val")), jc_value)
                self.assertEqual(reopened_caption.alignment, reopened_expected[alignment])
                self.assertEqual(reopened_caption.text, "Bảng. Kết quả")
                self.assertFalse(reopened_caption.runs[0].bold)
                self.assertEqual(reopened_caption.runs[0].font.size.pt, 10)

        unsupported = sample_column(align="justify-all")
        before = copy.deepcopy(unsupported)
        with self.assertRaises(UnsupportedPresentation):
            add_blocks(Document(), [{"type": "columns", "columns": [unsupported]}], figures={})
        self.assertEqual(unsupported, before)

    def test_writer_fails_closed_for_stale_relation_and_keeps_legacy_adjacent_blocks(self):
        bad_column = sample_column()
        bad_column["content"] = [sample_table()]
        doc = Document()
        with self.assertRaises(Exception):
            add_blocks(doc, [{"type": "columns", "columns": [bad_column]}], figures={})

        legacy = sample_column(relation=False)
        doc = Document()
        add_blocks(doc, [{"type": "columns", "columns": [legacy]}], figures={})
        outer_cell = doc.tables[0].cell(0, 0)
        self.assertEqual(len(outer_cell.tables), 1)
        self.assertEqual(len(outer_cell.tables[0].rows), 2)  # source table, not a caption wrapper
        self.assertEqual(len(outer_cell.tables[0].cell(0, 0).tables), 0)

    def test_fake_ole_reflow_keeps_wrapper_full_width_and_caption_independent_of_data_grid(self):
        doc = Document()
        source_column = sample_column(align="justify")
        # Natural child grid can expand for OLE geometry; a source-fixed grid
        # must instead reject an object that cannot fit its declared cell.
        source_column["content"][0].pop("column_widths")
        add_blocks(doc, [{"type": "columns", "columns": [source_column]}], figures={})
        wrapper = doc.tables[0].cell(0, 0).tables[0]
        data = wrapper.cell(0, 0).tables[0]
        parent_width = sum(int(item.get(qn("w:w"))) for item in wrapper._tbl.tblGrid.findall(qn("w:gridCol")))
        data_before = [int(item.get(qn("w:w"))) for item in data._tbl.tblGrid.findall(qn("w:gridCol"))]
        plans = table_reflow.capture_table_layouts(doc)
        wrapper_plan = next(plan for plan in plans if plan["widths"] == [1])
        self.assertEqual(wrapper_plan["available"], parent_width)

        stream = io.BytesIO()
        doc.save(stream)
        with zipfile.ZipFile(io.BytesIO(stream.getvalue())) as original:
            root = etree.fromstring(original.read("word/document.xml"))
            tables = root.findall(".//w:tbl", NS)
            data_table = tables[2]
            paragraph = data_table.find(".//w:tc/w:p", NS)
            run = etree.SubElement(paragraph, qn("w:r"))
            obj = etree.SubElement(run, qn("w:object"))
            etree.SubElement(obj, f"{{{V}}}shape", style="width:100pt;height:12pt")
            etree.SubElement(obj, f"{{{O}}}OLEObject", ProgID="Equation.DSMT4")
            self.assertEqual(len(root.findall(".//w:object//o:OLEObject", NS)), 1)
            output = io.BytesIO()
            with zipfile.ZipFile(output, "w") as package:
                for item in original.infolist():
                    package.writestr(item, etree.tostring(root) if item.filename == "word/document.xml" else original.read(item))
                package.writestr("word/embeddings/oleObject1.bin", b"synthetic caption relation OLE")

        result = table_reflow.reflow_docx_tables(output.getvalue(), plans)
        self.assertNotEqual(result, output.getvalue(), "synthetic OLE should force a real document.xml reflow")
        with zipfile.ZipFile(io.BytesIO(result)) as package:
            root = etree.fromstring(package.read("word/document.xml"))
            tables_after = root.findall(".//w:tbl", NS)
            wrapper_after, data_after = tables_after[1], tables_after[2]
            wrapper_grid = sum(int(item.get(qn("w:w"))) for item in wrapper_after.findall("./w:tblGrid/w:gridCol", NS))
            data_grid_after = [int(item.get(qn("w:w"))) for item in data_after.findall("./w:tblGrid/w:gridCol", NS)]
            self.assertEqual(wrapper_grid, parent_width)
            self.assertEqual(wrapper_after.find("./w:tr[2]/w:tc/w:p//w:t", NS).text, "Bảng. Kết quả")
            self.assertEqual(wrapper_after.find("./w:tr[2]/w:tc/w:p/w:pPr/w:jc", NS).get(qn("w:val")), "both")
            self.assertEqual(len(data_grid_after), len(data_before))
            self.assertGreater(sum(data_grid_after), sum(data_before), "synthetic OLE should exercise actual child-grid reflow")
            self.assertGreaterEqual(sum(data_grid_after), 100 * 20)
            self.assertEqual(package.read("word/embeddings/oleObject1.bin"), b"synthetic caption relation OLE")
        reopened = Document(io.BytesIO(result))
        reopened_caption = reopened.tables[0].cell(0, 0).tables[0].cell(1, 0).paragraphs[0]
        self.assertEqual(reopened_caption.alignment, WD_ALIGN_PARAGRAPH.JUSTIFY)

    def test_latex_header_loads_caption_package_only_when_structured_relation_exists(self):
        legacy = get_raw_latex({}, [], include_header=True)
        question = {
            "id": "caption-q", "question_type": "oe",
            "content": {"type": "doc", "content": [{"type": "columns", "columns": [sample_column()]}]},
            "solution": {"type": "doc", "content": []},
        }
        with_relation = get_raw_latex({}, [question], include_header=True)
        self.assertNotIn(r"\usepackage{caption}", legacy)
        self.assertIn(r"\usepackage{caption}", with_relation)
        self.assertIn(r"\captionof*{table}{", with_relation)


if __name__ == "__main__":
    unittest.main()
