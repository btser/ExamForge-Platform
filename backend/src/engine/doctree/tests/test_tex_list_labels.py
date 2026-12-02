"""Parser/schema regressions for retaining enumitem labels as metadata.

No TeX renderer, export service, MathType worker, or Office application is used.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from docx import Document

from doctree.read.tex import BadSource, UnknownCommand, read_field, read_tex_block
from doctree.schema import validate
from doctree.write.docx import add_blocks


ROOT = Path(__file__).resolve().parents[5]


def _only_list(source: str) -> dict:
    doc, _ = read_field(source)
    nodes = [node for node in doc["content"] if node.get("type") == "list"]
    if len(nodes) != 1:
        raise AssertionError(f"expected one top-level list, found {len(nodes)}: {doc['content']!r}")
    return nodes[0]


def _body_text(node: dict) -> list[str]:
    """Flatten only visible paragraph text, preserving item boundaries."""
    values: list[str] = []
    for item in node.get("items", []):
        for block in item:
            if block.get("type") == "paragraph":
                values.append("".join(part.get("text", "") for part in block.get("content", [])
                                      if part.get("type") == "text"))
            elif block.get("type") == "list":
                values.extend(_body_text(block))
    return values


def _lists(node):
    if isinstance(node, dict):
        if node.get("type") == "list":
            yield node
        for value in node.values():
            yield from _lists(value)
    elif isinstance(node, list):
        for value in node:
            yield from _lists(value)


def _extract_enumerate(source: str, label: str) -> str:
    """Select one real enumerate block by its label and balance nested enums."""
    begin = re.compile(r"\\begin\{enumerate\}\s*\[label=" + re.escape(label) + r"\]")
    match = begin.search(source)
    if not match:
        raise AssertionError(f"enumerate label {label!r} not found")
    token = re.compile(r"\\(?P<action>begin|end)\{enumerate\}")
    depth = 0
    for env in token.finditer(source, match.start()):
        depth += 1 if env.group("action") == "begin" else -1
        if depth == 0:
            return source[match.start():env.end()]
    raise AssertionError(f"unterminated enumerate with label {label!r}")


def _minimal_list(*, label_format_marker=..., start_marker=...) -> dict:
    node = {"type": "list", "ordered": True,
            "items": [[{"type": "paragraph", "content": [{"type": "text", "text": "alpha"}]}]]}
    if label_format_marker is not ...:
        node["label_format"] = label_format_marker
    if start_marker is not ...:
        node["start"] = start_marker
    return node


class TexListLabelTests(unittest.TestCase):
    def test_common_enumitem_labels_keep_raw_format_and_do_not_change_item_content(self):
        samples = [
            (r"(\arabic*)", "(1)"),
            (r"\Roman*.", "I."),
            (r"\alph*.", "a."),
        ]
        baseline_body = _only_list(r"\begin{enumerate}\item First\item Second\end{enumerate}")
        for label, _visual_example in samples:
            with self.subTest(label=label):
                node = _only_list(rf"\begin{{enumerate}}[label={label}]\item First\item Second\end{{enumerate}}")
                self.assertEqual(node.get("label_format"), label)
                self.assertNotIn("start", node)
                self.assertEqual(_body_text(node), _body_text(baseline_body))
        self.assertEqual(baseline_body, {
            "type": "list", "ordered": True,
            "items": [
                [{"type": "paragraph", "content": [{"type": "text", "text": "First"}]}],
                [{"type": "paragraph", "content": [{"type": "text", "text": "Second"}]}],
            ],
        })

    def test_balanced_options_and_nested_lists_keep_independent_metadata(self):
        source = (
            r"\begin{enumerate}[label={\textbf{A,B [\alph*]}},start={-2},nosep]"
            r"\item Outer one "
            r"\begin{itemize}[label={\textbullet},leftmargin=2em]"
            r"\item Inner one\item Inner two\end{itemize}"
            r"\item Outer two\end{enumerate}"
        )
        outer = _only_list(source)
        self.assertEqual(outer["label_format"], r"\textbf{A,B [\alph*]}" )
        self.assertEqual(outer["start"], -2)
        inner_nodes = [block for item in outer["items"] for block in item if block.get("type") == "list"]
        self.assertEqual(len(inner_nodes), 1)
        inner = inner_nodes[0]
        self.assertFalse(inner["ordered"])
        self.assertEqual(inner["label_format"], r"\textbullet")
        self.assertNotIn("start", inner)
        self.assertEqual(_body_text(outer), ["Outer one", "Inner one", "Inner two", "Outer two"])

    def test_real_002_008_009_snippets_capture_only_their_label_metadata(self):
        expectations = [
            ("002.tex", r"(\arabic*)", r"(\arabic*)"),
            ("002.tex", r"(\Roman*)", r"(\Roman*)"),
            ("008.tex", r"\alph*.", r"\alph*."),
            ("009.tex", r"\alph*.", r"\alph*."),
        ]
        for name, search_label, expected in expectations:
            with self.subTest(file=name):
                text = (ROOT / "test_latex" / name).read_text(encoding="utf-8")
                snippet = _extract_enumerate(text, search_label)
                node = _only_list(snippet)
                self.assertEqual(node["label_format"], expected)
                self.assertNotIn("start", node)
                self.assertTrue(node["items"])
                self.assertTrue(all(item for item in node["items"]))

    def test_labels_survive_table_cells_and_minipage_content(self):
        samples = [
            r"\begin{tabular}{l}\begin{enumerate}[label=\alph*.]\item Table item\end{enumerate}\end{tabular}",
            r"\begin{minipage}{.4\textwidth}\begin{enumerate}[label=(\Roman*)]\item Minipage item\end{enumerate}\end{minipage}",
        ]
        expected = [r"\alph*.", r"(\Roman*)"]
        for source, label in zip(samples, expected):
            with self.subTest(source=source[:24]):
                doc, _ = read_field(source)
                nodes = list(_lists(doc))
                self.assertEqual(len(nodes), 1)
                self.assertEqual(nodes[0]["label_format"], label)

    def test_empty_label_is_preserved_as_explicit_metadata(self):
        node = _only_list(r"\begin{enumerate}[label={}]\item Unnumbered\end{enumerate}")
        self.assertIn("label_format", node)
        self.assertEqual(node["label_format"], "")
        self.assertEqual(_body_text(node), ["Unnumbered"])

    def test_nonlabel_options_are_consumed_without_label_metadata_or_junk_items(self):
        node = _only_list(r"\begin{enumerate}[nosep,leftmargin=2em,align=left]\item Alpha\item Beta\end{enumerate}")
        self.assertNotIn("label_format", node)
        self.assertNotIn("start", node)
        self.assertEqual(_body_text(node), ["Alpha", "Beta"])

    def test_unknown_commands_are_masked_only_inside_leading_list_options(self):
        source = r"\begin{ex}\begin{enumerate}[label=\futurelabel{\alph*},mystyle=\otherlayout]\item Alpha\end{enumerate}\end{ex}"
        with self.assertRaises(UnknownCommand):
            read_tex_block(r"\begin{ex}\unknownlayout{outside}\item Alpha\end{ex}")
        records, _ = read_tex_block(source)
        lists = list(_lists(records))
        self.assertEqual(len(lists), 1)
        self.assertEqual(lists[0]["label_format"], r"\futurelabel{\alph*}")
        self.assertEqual(_body_text(lists[0]), ["Alpha"])

        ignored_regions = (
            r"\begin{ex}$\begin{enumerate}[unclosed fake option$ plain text\end{ex}",
            r"\begin{ex}\begin{tikzpicture}\node {\begin{enumerate}[};\end{tikzpicture} plain text\end{ex}",
            "\\begin{ex}% fake \\begin{enumerate}[unclosed option\nPlain text\\end{ex}",
        )
        for block in ignored_regions:
            with self.subTest(block=block[:32]):
                parsed, _ = read_tex_block(block)
                self.assertTrue(parsed)

    def test_unclosed_leading_list_option_fails_before_consuming_item_body(self):
        with self.assertRaises(BadSource):
            _only_list(r"\begin{enumerate}[label={\alph*}\item Must not be swallowed\end{enumerate}")

    def test_start_values_and_schema_metadata_types(self):
        for source, expected in ((r"start=0", 0), (r"start=-4", -4), (r"start={+3}", 3)):
            with self.subTest(start=source):
                self.assertEqual(_only_list(rf"\begin{{enumerate}}[label=\arabic*,{source}]\item X\end{{enumerate}}")["start"], expected)

        valid = {"type": "doc", "content": [_minimal_list(label_format_marker=r"(\roman*).", start_marker=-1)]}
        self.assertEqual(validate(valid), [])
        for invalid in (True, False, "2", 2.0, None):
            with self.subTest(invalid=invalid):
                doc = {"type": "doc", "content": [_minimal_list(start_marker=invalid)]}
                self.assertTrue(any("start" in error for error in validate(doc)), validate(doc))
        for invalid in (None, 7):
            with self.subTest(label=invalid):
                doc = {"type": "doc", "content": [_minimal_list(label_format_marker=invalid)]}
                self.assertTrue(any("label_format" in error for error in validate(doc)), validate(doc))
        self.assertEqual(validate({"type": "doc", "content": [_minimal_list(label_format_marker="")]}), [])

    def test_docx_writer_applies_label_metadata_as_plain_paragraph_text(self):
        from_plain = {"type": "doc", "content": [_minimal_list()]}
        with_metadata = {"type": "doc", "content": [_minimal_list(label_format_marker=r"(\alph*)", start_marker=4)]}
        self.assertEqual(validate(from_plain), [])
        self.assertEqual(validate(with_metadata), [])
        outputs = []
        for doc in (from_plain, with_metadata):
            word = Document()
            add_blocks(word, doc["content"], figures={})
            outputs.append([paragraph.text for paragraph in word.paragraphs])
            self.assertTrue(all(paragraph._p.pPr is None or paragraph._p.pPr.numPr is None
                                for paragraph in word.paragraphs))
        self.assertEqual(outputs, [["1. alpha"], ["(d) alpha"]])


if __name__ == "__main__":
    unittest.main()
