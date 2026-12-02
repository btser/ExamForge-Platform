"""Word list writer regressions; no Pandoc, export worker, or Office needed."""
from __future__ import annotations

import base64
import re
import tempfile
import unittest
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn

from doctree.read.tex import read_field
from doctree.write.docx import add_blocks, add_list
from doctree.write.docx_list_labels import ListLabelError


ROOT = Path(__file__).resolve().parents[5]


def paragraph(text):
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


def list_node(*items, ordered=False, **metadata):
    return {"type": "list", "ordered": ordered,
            "items": [item if isinstance(item, list) else [paragraph(item)] for item in items],
            **metadata}


def extract_enumerate(source: str, label: str) -> str:
    opening = re.search(r"\\begin\{enumerate\}\s*\[label=" + re.escape(label) + r"\]", source)
    if opening is None:
        raise AssertionError(f"enumerate label {label!r} not found")
    token = re.compile(r"\\(?P<action>begin|end)\{enumerate\}")
    depth = 0
    for match in token.finditer(source, opening.start()):
        depth += 1 if match.group("action") == "begin" else -1
        if depth == 0:
            return source[opening.start():match.end()]
    raise AssertionError(f"unterminated enumerate with label {label!r}")


def visible_paragraphs(doc):
    return [p.text for p in doc.paragraphs]


def assert_plain_paragraph(test, p):
    ppr = p._p.pPr
    test.assertIsNone(ppr.numPr if ppr is not None else None, "plain text list must not use Word numbering")
    test.assertIsNone(ppr.tabs if ppr is not None else None, "plain text list must not depend on tab stops")
    test.assertEqual(p.style.name, "Normal")
    test.assertEqual(p.alignment, WD_ALIGN_PARAGRAPH.LEFT)
    fmt = p.paragraph_format
    test.assertEqual(fmt.left_indent, 0)
    test.assertEqual(fmt.right_indent, 0)
    test.assertEqual(fmt.first_line_indent, 0)


class DocxPlainListTests(unittest.TestCase):
    def test_real_002_008_009_labels_render_as_plain_visible_text(self):
        cases = (
            ("002.tex", r"(\arabic*)", ["(1)", "(2)"]),
            ("002.tex", r"(\Roman*)", ["(I)", "(II)"]),
            ("008.tex", r"\alph*.", ["a.", "b."]),
            ("009.tex", r"\alph*.", ["a.", "b."]),
        )
        for name, source_label, expected in cases:
            with self.subTest(file=name, label=source_label):
                source = (ROOT / "test_latex" / name).read_text(encoding="utf-8")
                field, _ = read_field(extract_enumerate(source, source_label))
                node = next(n for n in field["content"] if n.get("type") == "list")
                doc = Document()
                add_list(doc, node, figures={})
                texts = visible_paragraphs(doc)
                self.assertTrue(texts)
                for marker, text in zip(expected, texts):
                    self.assertTrue(text.startswith(marker), (marker, text))
                for p in doc.paragraphs:
                    assert_plain_paragraph(self, p)
                self.assertFalse(any("List Number" in style.name or "List Bullet" in style.name
                                     for style in [p.style for p in doc.paragraphs]))

    def test_default_markers_depth_counter_scope_and_custom_labels(self):
        inner_ordered = list_node("child", "child", ordered=True)
        inner_bullet = list_node("leaf", "leaf", ordered=False)
        node = list_node(
            [paragraph("outer A"), inner_ordered, inner_bullet, paragraph("outer A continuation")],
            [paragraph("custom" )], [paragraph("after custom")],
            ordered=True, start=3,
        )
        node["item_labels"] = [None, [{"type": "text", "text": "X)"}], None]
        doc = Document()
        add_list(doc, node, figures={})
        texts = visible_paragraphs(doc)
        self.assertEqual(texts, [
            "3. outer A", "(a) child", "(b) child", "• leaf", "• leaf",
            "outer A continuation", "X) custom", "4. after custom",
        ])
        for p in doc.paragraphs:
            assert_plain_paragraph(self, p)

        bullets = Document()
        add_list(bullets, list_node(
            [paragraph("one"), list_node("two", ordered=False)],
            "three", ordered=False), figures={})
        self.assertEqual(visible_paragraphs(bullets), ["• one", "– two", "• three"])
        self.assertTrue(bullets.paragraphs[1].runs[0].bold, "second-level itemize dash is bold")

        deep_bullets = list_node([
            paragraph("one"), list_node([
                paragraph("two"), list_node([
                    paragraph("three"), list_node("four", ordered=False)
                ], ordered=False)
            ], ordered=False)
        ], ordered=False)
        nested_bullets = Document()
        add_list(nested_bullets, deep_bullets, figures={})
        self.assertEqual(visible_paragraphs(nested_bullets), ["• one", "– two", "∗ three", "· four"])

        deep = list_node([
            paragraph("one"), list_node([
                paragraph("two"), list_node([
                    paragraph("three"), list_node("four", ordered=True)
                ], ordered=True)
            ], ordered=True)
        ], ordered=True)
        nested = Document()
        add_list(nested, deep, figures={})
        self.assertEqual(visible_paragraphs(nested), ["1. one", "(a) two", "i. three", "A. four"])

    def test_description_labels_are_plain_and_empty_labels_remain_empty(self):
        node = list_node(
            [paragraph("word definition")], [paragraph("math definition")],
            [paragraph("unlabeled")], ordered=False, list_kind="description",
        )
        node["item_labels"] = [
            [{"type": "text", "text": "Term:"}],
            [{"type": "math", "tex": r"$x_1$"}],
            [],
        ]
        doc = Document()
        batch = []
        add_list(doc, node, figures={}, math_batch=batch)
        self.assertEqual(visible_paragraphs(doc), ["Term: word definition", "$x_1$ math definition", "unlabeled"])
        self.assertEqual([(entry[0], entry[2]) for entry in batch], [("inline", r"$x_1$")])
        for p in doc.paragraphs:
            assert_plain_paragraph(self, p)

    def test_formatted_math_marker_and_explicit_labels_precede_first_table_or_math_block(self):
        formatted = Document()
        batch = []
        add_list(formatted, list_node("body", ordered=True, label_format=r"\textbf{(\alph*)} $x_1$", start=2),
                 figures={}, math_batch=batch)
        self.assertEqual(formatted.paragraphs[0].text, "(b) x_1 body")
        marked_runs = [run for run in formatted.paragraphs[0].runs if "(b)" in run.text]
        self.assertTrue(marked_runs)
        self.assertTrue(marked_runs[0].bold)
        self.assertEqual([(entry[0], entry[2]) for entry in batch], [("inline", "x_1")])

        table = {"type": "table", "rows": [[{"content": [{"type": "text", "text": "table first"}]}]]}
        items = [
            [table],
            [{"type": "math_block", "tex": r"y=2"}],
        ]
        explicit = list_node(*items, ordered=True)
        explicit["item_labels"] = [
            [{"type": "text", "text": "TABLE:"}],
            [{"type": "text", "text": "MATH:"}],
        ]
        word = Document()
        batch = []
        add_list(word, explicit, figures={}, math_batch=batch)
        body_tags = [child.tag.rsplit("}", 1)[-1] for child in word.element.body
                     if child.tag != qn("w:sectPr")]
        self.assertEqual(body_tags, ["p", "tbl", "p", "p"])
        self.assertEqual([p.text for p in word.paragraphs], ["TABLE:", "MATH:", "y=2"])
        self.assertEqual(word.tables[0].cell(0, 0).text, "table first")
        self.assertEqual([(entry[0], entry[2]) for entry in batch], [("display", "y=2")])

    def test_empty_custom_label_does_not_consume_counter_and_signed_start(self):
        node = list_node("first", "hidden marker", "next", ordered=True, start=-2)
        node["item_labels"] = [None, [], None]
        doc = Document()
        add_list(doc, node, figures={})
        self.assertEqual(visible_paragraphs(doc), ["-2. first", "hidden marker", "-1. next"])
        for p in doc.paragraphs:
            assert_plain_paragraph(self, p)

    def test_continuation_paragraphs_and_hard_break_keep_body_without_markers(self):
        node = list_node([
            paragraph("first line"), paragraph("continuation"),
            {"type": "paragraph", "content": [
                {"type": "text", "text": "before"}, {"type": "hard_break"},
                {"type": "text", "text": "after"},
            ]},
        ], ordered=True)
        doc = Document()
        add_list(doc, node, figures={})
        self.assertEqual(visible_paragraphs(doc), ["1. first line", "continuation", "before", "after"])
        for p in doc.paragraphs:
            assert_plain_paragraph(self, p)

    def test_nonparagraph_blocks_and_math_batch_keep_source_order(self):
        with tempfile.TemporaryDirectory() as temp:
            png = Path(temp) / "pixel.png"
            # Valid 1x1 transparent PNG, used only to ensure image block survives.
            png.write_bytes(base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j2ioAAAAASUVORK5CYII="))
            table = {"type": "table", "rows": [[{"content": [
                {"type": "text", "text": "table cell"}
            ]}]]}
            node = list_node([
                paragraph("before"), table,
                {"type": "math_block", "tex": r"x=1"},
                list_node("nested", ordered=True),
                {"type": "image", "figure_id": "fig"},
            ], ordered=True)
            doc = Document()
            batch = []
            from unittest.mock import patch
            with patch("doctree.write.docx._resolve_path", return_value=str(png)):
                add_blocks(doc, [node], figures={"fig": {"storage_path": "/static/images/pixel.png"}}, math_batch=batch)
            body_tags = [child.tag.rsplit("}", 1)[-1] for child in doc.element.body
                         if child.tag != qn("w:sectPr")]
            self.assertEqual(body_tags, ["p", "tbl", "p", "p", "p"])
            self.assertEqual(len(doc.tables), 1)
            self.assertEqual(doc.tables[0].cell(0, 0).text, "table cell")
            self.assertEqual(doc.tables[0].cell(0, 0).paragraphs[0].text, "table cell")
            self.assertEqual(doc.paragraphs[0].text, "1. before")
            self.assertEqual(doc.paragraphs[1].text, r"x=1")
            self.assertEqual(doc.paragraphs[2].text, "(a) nested")
            self.assertTrue(doc.paragraphs[3]._p.xpath(".//w:drawing"))
            self.assertEqual([(entry[0], entry[2]) for entry in batch], [("display", r"x=1")])

    def test_unsupported_label_formats_fail_instead_of_silent_fallback(self):
        for fmt, start, ordered in ((r"\alph*.", -1, True), (r"\alph*.", 27, True),
                                    (r"\Roman*.", 1_000_001, True),
                                    (r"\fnsymbol*.", 1, True), (r"\alph*.", 1, False)):
            with self.subTest(fmt=fmt, start=start, ordered=ordered):
                doc = Document()
                with self.assertRaises(ListLabelError):
                    add_list(doc, list_node("item", ordered=ordered, label_format=fmt, start=start), figures={})

    def test_zero_alpha_and_roman_counters_follow_latex_empty_label_behavior(self):
        for fmt in (r"\alph*", r"\Roman*"):
            with self.subTest(fmt=fmt):
                doc = Document()
                add_list(doc, list_node("item", ordered=True, label_format=fmt, start=0), figures={})
                self.assertEqual(visible_paragraphs(doc), ["item"])


if __name__ == "__main__":
    unittest.main()
