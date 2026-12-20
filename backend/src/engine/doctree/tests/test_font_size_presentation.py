"""Grouped regressions for scoped named font sizes across TreeDoc writers."""
from __future__ import annotations

import copy
import hashlib
import json
import unittest
from unittest.mock import patch

from docx import Document
from lxml import etree

from doctree.font_sizes import (
    FONT_SIZE_POINTS,
    FONT_SIZE_PROFILE,
    docx_font_size_points,
    font_size,
    font_size_points,
    mathtype_sized_tex,
    validate_source_font_profile,
)
from doctree.importer import _normalize_import_text, normalize_sizes, import_tex
from doctree.read.tex import BadSource, read_field
from doctree.schema import validate
from doctree.write.docx import add_blocks
from doctree.write.docx_math import finalize_math_document
from doctree.write.docx_math_mathtype import _document_cache_key
from doctree.write.docx_math_omml import (
    M_NS,
    apply_omml_font_size,
    flush_omml_math_batch,
    get_math_reference_size,
    set_math_reference_size,
)
from doctree.write.html import block_html
from doctree.write.tex import block_tex


def _walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _sized(value):
    return [node for node in _walk(value)
            if node.get("type") in {"text", "math", "math_block"}
            and "font_size" in node]


def _math(tex="x", size=None):
    node = {"type": "math", "tex": tex}
    if size is not None:
        node["font_size"] = size
    return node


class FontSizePresentationTests(unittest.TestCase):
    def test_upload_sizes_are_local_to_the_question(self):
        source = r"""\documentclass[12pt]{article}
        \begin{document}
        \centerline{\fontsize{12}{0}\textbf{Title}}
        \begin{ex}{\fontsize{14}{16}\selectfont First $x$.}\end{ex}
        \begin{ex}\fontsize{\custom}{12}\selectfont Second.\end{ex}
        \begin{ex}Third.\end{ex}
        \end{document}"""
        with patch("doctree.importer.read_source", return_value=source):
            rows = import_tex("sample.tex", 1, "Toán", 12, None, None, 1, ".")
        self.assertEqual(len(rows), 3)
        self.assertIn("fontsize", str(rows[1]["warnings"]))
        self.assertNotIn("fontsize", str(rows[0]))
        self.assertNotIn("fontsize", str(rows[2]))

    def test_table_scale_and_drawing_source(self):
        drawing = r"\begin{tikzpicture}\node[font=\fontsize{8}{10}\selectfont]{X};\end{tikzpicture}"
        self.assertEqual(normalize_sizes(drawing, 12), (drawing, []))
        for base, size in [(12, "9"), (10, "7.5")]:
            source = (rf"\fontsize{{{size}pt}}{{11pt}}\selectfont"
                      r"\begin{tabular}{c}A\end{tabular} After")
            normalized, warnings = normalize_sizes(source, base)
            self.assertFalse(warnings)
            doc, _ = read_field(normalized)
            table, after = doc["content"]
            cell = table["rows"][0][0]["content"][0]
            self.assertEqual(font_size_points(cell["font_size"]), 9)
            self.assertNotIn("font_size", after["content"][0])
            self.assertIn("font-size:9pt", block_html(doc["content"], figures={}))
            self.assertIn(r"\fontsize{9pt}", block_tex(doc["content"], figures={}))
            word = Document()
            add_blocks(word, doc["content"], figures={})
            runs = word.tables[0].cell(0, 0).paragraphs[0].runs
            self.assertEqual(next(r for r in runs if r.text == "A").font.size.pt, 9)

    def test_named_profile_is_explicit_and_rejects_unknown_or_malformed_sizes(self):
        self.assertEqual(font_size("footnotesize"), {
            "name": "footnotesize", "profile": "examforge-article12-v1",
        })
        self.assertEqual(font_size_points(font_size("normalsize")), 12)
        self.assertEqual(font_size_points(font_size("small")), 11)
        self.assertEqual(font_size_points(font_size("footnotesize")), 10)
        self.assertEqual(set(FONT_SIZE_POINTS), {
            "tiny", "scriptsize", "footnotesize", "small", "normalsize",
            "large", "Large", "LARGE", "huge", "Huge",
        })
        self.assertEqual(FONT_SIZE_PROFILE, "examforge-article12-v1")
        self.assertEqual(docx_font_size_points(17.28), 17.5)
        reference = Document().add_paragraph().add_run("sized")
        set_math_reference_size(reference, 17.28)
        self.assertEqual(get_math_reference_size(reference), 17.28)
        self.assertEqual(reference.font.size.pt, 17.5)
        for invalid in (
            None, {}, {"name": "small"},
            {"name": "small", "profile": "unknown"},
            {"name": "Huge", "profile": FONT_SIZE_PROFILE, "extra": True},
            {"name": "not-a-size", "profile": FONT_SIZE_PROFILE},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                font_size_points(invalid)
        with self.assertRaises(ValueError):
            font_size("unknown")

        validate_source_font_profile(r"\documentclass[12pt]{article} \small text")
        validate_source_font_profile(r"$\fontsize{10}{12}x$")
        validate_source_font_profile(r"\begin{tikzpicture}\fontsize{10}{12}\end{tikzpicture}")
        for source in (
            r"\documentclass[10pt]{article} \small text",
            r"\documentclass[12pt]{unknownclass} \small text",
            r"\newcommand{\small}{changed} \small text",
            r"\fontsize{10}{12} text",
            r"\relsize{-1} text",
            r"\larger text",
            r"\smaller text",
        ):
            with self.subTest(source=source), self.assertRaises(ValueError):
                validate_source_font_profile(source)
        for source in (r"\fontsize{10}{12} text", r"\relsize{-1} text", r"\larger text",
                       r"\smaller text", r"\foo{\small text}"):
            with self.subTest(reader_source=source), self.assertRaises(BadSource):
                read_field(source)

    def test_parser_scopes_named_size_to_text_math_and_nested_reset_without_changing_tex(self):
        source = (
            r"{\footnotesize Small text $x^2$ \textbf{bold} "
            r"{\normalsize Normal reset $y_1$} small again $z$ "
            r"\begin{description}\item[Step]Body\end{description}} outside $w$"
        )
        tree, _ = read_field(source)
        self.assertEqual(validate(tree), [])
        sized = _sized(tree)
        text_nodes = [node for node in sized if node.get("type") == "text"]
        by_tex = {node.get("tex"): node for node in sized if node.get("type") == "math"}
        small_text = next(node for node in text_nodes if node["text"].startswith("Small text"))
        normal_text = next(node for node in text_nodes if node["text"].startswith("Normal reset"))
        small_again = next(node for node in text_nodes if "small again" in node["text"])
        self.assertEqual(small_text["font_size"], font_size("footnotesize"))
        self.assertEqual(next(node for node in text_nodes if node["text"] == "bold")["font_size"], font_size("footnotesize"))
        self.assertEqual(by_tex["x^2"]["font_size"], font_size("footnotesize"))
        self.assertEqual(normal_text["font_size"], font_size("normalsize"))
        self.assertEqual(by_tex["y_1"]["font_size"], font_size("normalsize"))
        self.assertEqual(small_again["font_size"], font_size("footnotesize"))
        self.assertEqual(by_tex["z"]["font_size"], font_size("footnotesize"))
        label = next(node for node in _walk(tree) if node.get("type") == "text" and node.get("text") == "Step")
        self.assertEqual(label["font_size"], font_size("footnotesize"))
        self.assertNotIn("font_size", by_tex.get("w", {}))
        self.assertEqual(by_tex["x^2"]["tex"], "x^2", "size metadata must not rewrite math TeX")
        self.assertNotIn(r"\footnotesize", repr(tree))
        self.assertNotIn(r"\normalsize", repr(tree))

        block_source = r"{\footnotesize " + "\n\n" + r"\[x+1\]" + "\n\n}"
        block_tree, _ = read_field(block_source)
        math_block = next(node for node in _walk(block_tree) if node.get("type") == "math_block")
        self.assertEqual(math_block["tex"], "x+1")
        self.assertEqual(math_block["font_size"], font_size("footnotesize"))
        self.assertEqual([node["type"] for node in block_tree["content"]], ["math_block"])

    def test_font_scope_survives_paragraph_boundaries_after_nested_size_reset(self):
        source = (
            r"{\footnotesize First paragraph."
            "\n\n"
            r"{\normalsize Nested normal paragraph.}"
            "\n\n"
            r"Back in footnotesize at paragraph start without math."
            "\n\n"
            r"Another small paragraph with $x_1^2$.}"
            "\n\n"
            r"Outside paragraph."
        )
        tree, _ = read_field(source)
        self.assertEqual(validate(tree), [])
        paragraphs = [node for node in tree["content"] if node["type"] == "paragraph"]
        self.assertEqual(len(paragraphs), 5)
        texts = ["".join(n.get("text", "") for n in p["content"]) for p in paragraphs]
        self.assertEqual(texts[0], "First paragraph.")
        self.assertEqual(texts[1], "Nested normal paragraph.")
        self.assertEqual(texts[2], "Back in footnotesize at paragraph start without math.")
        self.assertEqual(texts[3], "Another small paragraph with .")
        self.assertEqual(texts[4], "Outside paragraph.")
        self.assertEqual(paragraphs[0]["content"][0]["font_size"], font_size("footnotesize"))
        self.assertEqual(paragraphs[1]["content"][0]["font_size"], font_size("normalsize"))
        self.assertEqual(paragraphs[2]["content"][0]["font_size"], font_size("footnotesize"))
        self.assertEqual(paragraphs[3]["content"][0]["font_size"], font_size("footnotesize"))
        self.assertEqual(paragraphs[4]["content"][0].get("font_size"), None)
        formula = next(n for n in _walk(paragraphs[3]) if n.get("type") == "math")
        self.assertEqual(formula["font_size"], font_size("footnotesize"))

    def test_size_scope_restores_across_table_cells_and_minipage_siblings(self):
        tree, _ = read_field(
            r"\begin{tabular}{cc}{\small A $x$}&B $y$\\C & D $z$\end{tabular}"
            r"\begin{minipage}{.5\textwidth}{\footnotesize Left $u$}\end{minipage}"
            r"\begin{minipage}{.5\textwidth}Right $v$\end{minipage}"
        )
        self.assertEqual(validate(tree), [])
        sized = _sized(tree)
        small = font_size("small")
        foot = font_size("footnotesize")
        self.assertTrue(any(n.get("text") == "A " and n["font_size"] == small for n in sized))
        self.assertTrue(any(n.get("tex") == "x" and n["font_size"] == small for n in sized))
        self.assertFalse(any(n.get("text", "").strip() == "B" and "font_size" in n for n in _walk(tree)))
        self.assertFalse(any(n.get("tex") in {"y", "z"} and "font_size" in n for n in _walk(tree)))
        self.assertTrue(any(n.get("text") == "Left " and n["font_size"] == foot for n in sized))
        self.assertFalse(any(n.get("text", "").strip() == "Right" and "font_size" in n for n in _walk(tree)))
        self.assertFalse(any(n.get("tex") == "v" and "font_size" in n for n in _walk(tree)))

    def test_schema_importer_html_and_tex_roundtrip_keep_the_size_metadata(self):
        tree, _ = read_field(r"{\small Label $x+1$ and \textbf{bold}} plain $y$")
        self.assertEqual(validate(tree), [])
        imported = _normalize_import_text(copy.deepcopy(tree))
        self.assertEqual(json.loads(json.dumps(imported)), imported)
        original_bold = next(node for node in _walk(tree) if node.get("text") == "bold")
        imported_bold = next(node for node in _walk(imported) if node.get("text") == "bold")
        self.assertEqual(original_bold["font_size"], font_size("small"))
        self.assertEqual(imported_bold["font_size"], font_size("small"))
        self.assertNotIn("marks", imported_bold)

        html = block_html(tree["content"], figures={})
        self.assertIn("font-size:11pt", html)
        self.assertIn("bold", html)
        self.assertIn("x+1", html)
        self.assertNotIn(r"\small", html)
        serialized = block_tex(tree["content"], figures={})
        self.assertIn(r"\small", serialized)
        self.assertIn("$x+1$", serialized)
        reparsed, _ = read_field(serialized)
        def content_signature(value):
            return [(node["type"], node.get("tex"), node.get("text", "").strip(), node.get("font_size"))
                    for node in _sized_or_math(value)
                    if node.get("type") != "text" or node["text"].strip()]

        self.assertEqual(content_signature(reparsed), content_signature(tree))

        invalid = {"type": "doc", "content": [{
            "type": "paragraph", "content": [{
                "type": "text", "text": "bad",
                "font_size": {"name": "small", "profile": "unknown"},
            }],
        }]}
        errors = validate(invalid)
        self.assertTrue(errors, "schema must reject unknown or malformed size profiles")

    def test_docx_text_omml_and_mathtype_fallback_apply_explicit_points(self):
        footnote = font_size("footnotesize")
        normal = font_size("normalsize")
        tree = [{"type": "paragraph", "content": [
            {"type": "text", "text": "small", "font_size": footnote},
            _math("x^2", footnote),
            {"type": "text", "text": "normal", "font_size": normal},
            _math("y_1", normal),
        ]}, {"type": "math_block", "tex": "z=1", "font_size": footnote}]
        doc = Document()
        math_batch = []
        add_blocks(doc, tree, figures={}, math_batch=math_batch)
        runs = [run for paragraph in doc.paragraphs for run in paragraph.runs]
        self.assertEqual([run.font.size.pt for run in runs if run.text in {"small", "normal"}], [10, 12])
        self.assertEqual([entry[2] for entry in math_batch], ["x^2", "y_1", "z=1"])
        self.assertEqual([get_math_reference_size(entry[1]) for entry in math_batch], [10, 12, 10])

        ns = {
            "m": M_NS,
            "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
        }
        def fresh_omath():
            return etree.fromstring(
                f'<m:oMath xmlns:m="{M_NS}"><m:r><m:t>x</m:t></m:r></m:oMath>'.encode()
            )

        sized_probe = fresh_omath()
        apply_omml_font_size(sized_probe, 10)
        self.assertEqual(sized_probe.xpath(".//m:r/w:rPr/w:sz/@w:val", namespaces=ns), ["20"])
        authored_size = etree.fromstring(
            f'<m:oMath xmlns:m="{M_NS}" xmlns:w="{ns["w"]}">'
            '<m:r><w:rPr><w:sz w:val="30"/></w:rPr><m:t>explicit</m:t></m:r>'
            '<m:r><m:t>inherited</m:t></m:r></m:oMath>'.encode()
        )
        apply_omml_font_size(authored_size, 10)
        self.assertEqual(
            authored_size.xpath(".//m:r/w:rPr/w:sz/@w:val", namespaces=ns), ["30", "20"],
            "formula-authored run size remains explicit while inherited runs get the node size",
        )
        for run in authored_size.xpath(".//m:r", namespaces=ns):
            child_names = [etree.QName(child).localname for child in run]
            self.assertIn(child_names, (["rPr", "t"], ["t", "rPr"]))
        original_render = patch(
            "doctree.write.docx_math_omml.render_formulas",
            return_value=[fresh_omath(), fresh_omath(), fresh_omath()],
        )
        with original_render:
            flush_omml_math_batch(doc, math_batch)
        math_nodes = doc.element.xpath(".//*[local-name()='oMath']")
        self.assertEqual(len(math_nodes), 3)
        self.assertEqual(
            [node.xpath(".//m:r/w:rPr/w:sz/@w:val", namespaces=ns) for node in math_nodes],
            [["20"], ["24"], ["20"]],
        )

        set_math_reference_size(math_batch[0][1], 10)
        self.assertEqual(mathtype_sized_tex("x^2", get_math_reference_size(math_batch[0][1])),
                         r"\style{font-size:10pt}{x^2}")
        with patch("doctree.write.docx_math.flush_omml_math_batch"), patch(
            "doctree.write.docx_math_mathtype.convert_docx_formulas", return_value=b"converted"
        ) as convert, patch("doctree.write.table_reflow.capture_table_layouts", return_value=[]), patch(
            "doctree.write.table_reflow.reflow_docx_tables", return_value=b"converted"
        ):
            finalize_math_document(doc, [math_batch[0]], "mathtype")
        self.assertEqual(convert.call_args.args[1], [r"\style{font-size:10pt}{x^2}"])

        docx_bytes = b"same-docx"
        legacy_digest = hashlib.sha256()
        legacy_digest.update(b"mathtype-docx-provider-v18-odot-mtextra-explicit\0")
        legacy_digest.update(docx_bytes)
        legacy_digest.update(json.dumps(["x^2"], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertEqual(_document_cache_key(docx_bytes, ["x^2"]), legacy_digest.hexdigest())
        self.assertNotEqual(
            _document_cache_key(docx_bytes, [r"\style{font-size:10pt}{x^2}"]),
            _document_cache_key(docx_bytes, ["x^2"]),
            "sized formulas must not reuse pre-EQN_PREFS MathType documents",
        )


def _sized_or_math(value):
    return [node for node in _walk(value)
            if node.get("type") in {"text", "math", "math_block"}]


if __name__ == "__main__":
    unittest.main()
