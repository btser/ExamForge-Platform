"""Stage-two regressions for LaTeX description lists and explicit item labels.

The tests exercise the parser, TreeDoc schema, and in-process writers only.
They do not compile TeX, call an export service, or launch Office/MathType.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from docx import Document

from doctree.read.tex import read_field
from doctree.schema import validate
from doctree.write.docx import add_blocks
from doctree.write.html import block_html
from doctree.write.tex import block_tex


ROOT = Path(__file__).resolve().parents[5]


def _walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _descriptions(value):
    return [node for node in _walk(value) if node.get("type") == "list" and node.get("list_kind") == "description"]


def _text(nodes):
    return "".join(node.get("text", "") for node in _walk(nodes) if node.get("type") == "text")


def _math(nodes):
    return [node["tex"] for node in _walk(nodes) if node.get("type") == "math"]


def _extract_enumerate(source: str, label: str) -> str:
    pattern = re.compile(r"\\begin\{enumerate\}\s*\[label=" + re.escape(label) + r"\]")
    match = pattern.search(source)
    if not match:
        raise AssertionError(f"enumitem list {label!r} not found")
    tokens = re.compile(r"\\(?P<action>begin|end)\{enumerate\}")
    depth = 0
    for token in tokens.finditer(source, match.start()):
        depth += 1 if token.group("action") == "begin" else -1
        if depth == 0:
            return source[match.start():token.end()]
    raise AssertionError("enumerate list is unterminated")


def _extract_description(source: str) -> str:
    start = source.find(r"\begin{description}")
    if start < 0:
        raise AssertionError("description environment not found")
    tokens = re.compile(r"\\(?P<action>begin|end)\{description\}")
    depth = 0
    for token in tokens.finditer(source, start):
        depth += 1 if token.group("action") == "begin" else -1
        if depth == 0:
            return source[start:token.end()]
    raise AssertionError("description list is unterminated")


class TexDescriptionTests(unittest.TestCase):
    def test_real_002_description_has_four_outer_items_and_two_nested_terms(self):
        tex = (ROOT / "test_latex" / "002.tex").read_text(encoding="utf-8")
        source = _extract_enumerate(tex, r"(\Roman*)")
        doc, _ = read_field(source)
        root_lists = [node for node in doc["content"] if node.get("type") == "list"]
        self.assertEqual(len(root_lists), 1)
        root = root_lists[0]
        self.assertTrue(root["ordered"])
        self.assertEqual(len(root["items"]), 4)
        descriptions = _descriptions(root)
        self.assertEqual(len(descriptions), 1)
        description = descriptions[0]
        self.assertEqual(len(description["items"]), 2)
        self.assertEqual(description["item_labels"], [
            [{"type": "text", "text": "Bước 1:"}],
            [{"type": "text", "text": "Bước 2:"}],
        ])
        self.assertNotIn(r"\begin{description}", repr(root))
        self.assertNotIn(r"\item[", repr(root))
        self.assertIn("Đổ nước từ trong cùng một bình chứa", _text(description["items"]))
        self.assertIn("nhiệt độ", _text(description["items"]))

    def test_nested_lists_in_table_and_minipage_keep_labels_math_and_inline_marks(self):
        source = (
            r"\begin{tabular}{l}"
            r"\begin{description}\item[\textbf{Nhãn}, $x^2$:] Cell $y_1$ "
            r"\begin{enumerate}[label=\alph*.]\item Enum child "
            r"\begin{itemize}\item Bullet child\end{itemize}\end{enumerate}"
            r"\begin{description}\item[Inner:] Inner body\end{description}"
            r"\end{description}\\"
            r"\end{tabular}"
            r"\begin{minipage}{.4\textwidth}"
            r"\begin{description}\item[$z_0$] Mini body $q_1$\end{description}"
            r"\end{minipage}"
        )
        doc, _ = read_field(source)
        descriptions = _descriptions(doc)
        self.assertEqual(len(descriptions), 3)
        labels = [description["item_labels"] for description in descriptions]
        self.assertEqual(_text(labels[0][0]), "Nhãn, :")
        self.assertEqual(_math(labels[0][0]), ["x^2"])
        self.assertTrue(any(part.get("marks") == ["bold"] for part in _walk(labels[0][0]) if part.get("type") == "text"))
        self.assertEqual(_text(labels[1][0]), "Inner:")
        self.assertEqual(_math(labels[2][0]), ["z_0"])
        self.assertCountEqual(_math(doc), ["x^2", "y_1", "z_0", "q_1"])
        self.assertIn("Enum child", _text(doc))
        self.assertIn("Bullet child", _text(doc))
        self.assertEqual(validate(doc), [])

    def test_none_empty_and_explicit_labels_remain_distinct_across_writers_and_roundtrip(self):
        source = (
            r"\begin{description}"
            r"\item[Term:] Definition with $a+b$."
            r"\item[] Explicit empty label."
            r"\item No explicit label."
            r"\item[{Term]}] Definition with a closing bracket in its label."
            r"\end{description}"
        )
        doc, _ = read_field(source)
        node = _descriptions(doc)[0]
        self.assertEqual(node["item_labels"], [
            [{"type": "text", "text": "Term:"}], [], None,
            [{"type": "text", "text": "Term]"}],
        ])
        self.assertEqual(_math(node["items"]), ["a+b"])

        html = block_html(doc["content"], figures={})
        self.assertIn('class="doc-description"', html)
        self.assertIn("Term:", html)
        self.assertIn("Explicit empty label.", html)
        self.assertIn("No explicit label.", html)
        self.assertIn("Term]", html)
        self.assertNotIn("<ol", html)
        self.assertNotIn("<ul", html)

        tex = block_tex(doc["content"], figures={})
        self.assertIn(r"\begin{description}", tex)
        self.assertRegex(tex, r"\\item\[\{?Term:\}?\]")
        self.assertRegex(tex, r"\\item\[\{?\}?\]")
        self.assertIn(r"\item No explicit label.", tex)
        self.assertIn(r"\item[{Term]}]", tex)
        roundtrip, _ = read_field(tex)
        self.assertEqual(_descriptions(roundtrip)[0]["item_labels"], node["item_labels"])
        self.assertEqual(_math(roundtrip), ["a+b"])

        word = Document()
        math_batch = []
        add_blocks(word, doc["content"], figures={}, math_batch=math_batch)
        paragraphs = [paragraph.text for paragraph in word.paragraphs]
        self.assertTrue(any("Term:" in paragraph and "Definition" in paragraph for paragraph in paragraphs))
        self.assertTrue(any("Explicit empty label." in paragraph for paragraph in paragraphs))
        self.assertTrue(any("No explicit label." in paragraph for paragraph in paragraphs))
        self.assertTrue(any("Definition with a closing bracket" in paragraph for paragraph in paragraphs))
        self.assertEqual([entry[2] for entry in math_batch], ["a+b"])
        self.assertFalse(any(paragraph.style.name in ("List Number", "List Bullet") for paragraph in word.paragraphs))

    def test_labels_survive_items_whose_first_block_is_table_math_or_nested_list(self):
        source = (
            r"\begin{description}"
            r"\item[Table label] \begin{tabular}{l}Table body\end{tabular}"
            r"\item[Math label] $$\frac{a}{b}$$"
            r"\item[Nested label] \begin{itemize}\item Nested body\end{itemize}"
            r"\end{description}"
        )
        doc, _ = read_field(source)
        node = _descriptions(doc)[0]
        self.assertEqual([_text(label) for label in node["item_labels"]], ["Table label", "Math label", "Nested label"])
        self.assertEqual([item[0]["type"] for item in node["items"]], ["table", "math_block", "list"])
        self.assertEqual(validate(doc), [])

        word = Document()
        math_batch = []
        add_blocks(word, doc["content"], figures={}, math_batch=math_batch)
        self.assertEqual(len(word.tables), 1)
        self.assertIn("Table label", " ".join(paragraph.text for paragraph in word.paragraphs))
        self.assertIn("Math label", " ".join(paragraph.text for paragraph in word.paragraphs))
        self.assertIn("Nested label", " ".join(paragraph.text for paragraph in word.paragraphs))
        self.assertIn("Nested body", " ".join(paragraph.text for paragraph in word.paragraphs))
        self.assertEqual([entry[2] for entry in math_batch], [r"\frac{a}{b}"])

    def test_description_schema_rejects_invalid_kind_label_count_and_inline_nodes(self):
        valid_description = {
            "type": "list", "ordered": False, "list_kind": "description",
            "items": [[{"type": "paragraph", "content": [{"type": "text", "text": "body"}]}]],
            "item_labels": [[{"type": "text", "text": "Term"}]],
        }
        self.assertEqual(validate({"type": "doc", "content": [valid_description]}), [])
        invalid_nodes = [
            {**valid_description, "list_kind": "unknown"},
            {**valid_description, "item_labels": []},
            {**valid_description, "item_labels": ["Term"]},
            {**valid_description, "item_labels": [[{"type": "paragraph", "content": []}]]},
        ]
        for node in invalid_nodes:
            with self.subTest(node=node):
                self.assertTrue(validate({"type": "doc", "content": [node]}))

    def test_legacy_ordinary_lists_keep_old_tree_and_use_plain_word_markers(self):
        source = r"\begin{itemize}\item First\item Second\end{itemize}"
        doc, _ = read_field(source)
        node = [block for block in doc["content"] if block.get("type") == "list"][0]
        self.assertNotIn("list_kind", node)
        self.assertNotIn("item_labels", node)
        self.assertEqual(node["items"][0][0]["content"][0]["text"], "First")
        html = block_html(doc["content"], figures={})
        tex = block_tex(doc["content"], figures={})
        self.assertIn("<ul>", html)
        self.assertNotIn("<dl", html)
        self.assertIn(r"\begin{itemize}", tex)
        word = Document()
        add_blocks(word, doc["content"], figures={})
        self.assertEqual([paragraph.style.name for paragraph in word.paragraphs], ["Normal", "Normal"])
        self.assertEqual([paragraph.text for paragraph in word.paragraphs], ["• First", "• Second"])
        self.assertTrue(all(paragraph._p.pPr is None or paragraph._p.pPr.numPr is None
                            for paragraph in word.paragraphs))


if __name__ == "__main__":
    unittest.main()
