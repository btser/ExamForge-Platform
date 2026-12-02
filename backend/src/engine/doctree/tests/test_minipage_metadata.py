"""Round-trip and boundary tests for retained minipage metadata."""
from __future__ import annotations

import json
import math
import unittest

from docx import Document

from doctree.adapt import question_to_rec, remap_figure_ids
from doctree.figures import FigureStore
from doctree.importer import _normalize_import_text, _question_record
from doctree.presentation import (
    PresentationSyntaxError,
    UnsupportedPresentation,
    guard_column_presentation,
    serialize_minipage_header,
    validate_minipage_metadata,
)
from doctree.read.tex import read_field
from doctree.schema import validate
from doctree.write.docx import add_blocks
from doctree.write.html import block_html
from doctree.write.tex import block_tex


def only_column(document):
    columns = [node for node in document["content"] if node.get("type") == "columns"]
    if len(columns) != 1 or len(columns[0]["columns"]) != 1:
        raise AssertionError("expected one columns block with one minipage")
    return columns[0]["columns"][0]


def first_minipage_metadata(value):
    if isinstance(value, dict):
        if isinstance(value.get("minipage"), dict):
            return value["minipage"]
        for child in value.values():
            found = first_minipage_metadata(child)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = first_minipage_metadata(child)
            if found is not None:
                return found
    return None


def document_for(metadata, ratio=0.5, valign=None):
    column = {
            "width": ratio, "content": [{"type": "paragraph", "content": [
                {"type": "text", "text": "column body"},
            ]}], "minipage": metadata,
    }
    if valign is not None:
        column["valign"] = valign
    return {"type": "doc", "content": [{
        "type": "columns", "columns": [column],
    }]}


class MinipageMetadataTests(unittest.TestCase):
    def test_reader_retains_minipage_header_through_tex_serialization(self):
        source = (
            r"\begin{minipage}[t][2.5cm][b]{.333\textwidth}"
            r"\textbf{Caption} $x^2$"
            r"\end{minipage}"
        )
        original, _ = read_field(source)
        column = only_column(original)
        self.assertEqual(column["width"], 0.333)
        self.assertEqual(column["minipage"], {
            "width": r".333\textwidth", "position": "t", "height": "2.5cm", "inner_position": "b",
        })

        header = serialize_minipage_header(column["minipage"], column["width"])
        self.assertEqual(header, r"[t][2.5cm][b]{.333\textwidth}")
        tex = block_tex(original["content"], figures={})
        self.assertIn(r"\begin{minipage}[t][2.5cm][b]{.333\textwidth}", tex)
        recovered, _ = read_field(tex)
        self.assertEqual(only_column(recovered)["minipage"], column["minipage"])
        self.assertEqual(validate(original), [])
        self.assertEqual(validate(recovered), [])

    def test_metadata_preserves_missing_and_explicit_empty_slots(self):
        implicit, _ = read_field(r"\begin{minipage}{.5\linewidth}A\end{minipage}")
        explicit, _ = read_field(r"\begin{minipage}[]{.5\linewidth}A\end{minipage}")
        empty_chain, _ = read_field(r"\begin{minipage}[t][][b]{.5\linewidth}A\end{minipage}")

        self.assertEqual(only_column(implicit)["minipage"], {"width": r".5\linewidth"})
        self.assertEqual(only_column(explicit)["minipage"], {"width": r".5\linewidth", "position": ""})
        self.assertEqual(only_column(empty_chain)["minipage"], {
            "width": r".5\linewidth", "position": "t", "height": "", "inner_position": "b",
        })
        self.assertEqual(validate(implicit), [])
        self.assertEqual(validate(explicit), [])
        self.assertEqual(validate(empty_chain), [])

    def test_schema_validates_metadata_shape_slot_chain_and_relative_ratio(self):
        good = {"width": r".5\linewidth", "position": "t", "height": "2cm", "inner_position": "s"}
        for metadata, ratio, valid in (
            (good, 0.5, True),
            ({"width": r".5\textwidth"}, 0.5, True),
            ({"width": r".5\linewidth", "position": ""}, 0.5, True),
            ({"width": r".4\linewidth"}, 0.5, False),
            ({"width": r".5\linewidth", "inner_position": "b"}, 0.5, False),
            ({"width": r".5\linewidth", "height": "2cm"}, 0.5, False),
            ({"width": r".5\linewidth", "position": "x"}, 0.5, False),
            ({"width": r".5\linewidth", "position": "t", "inner_position": "b"}, 0.5, False),
            ({"width": r".5\linewidth", "unexpected": True}, 0.5, False),
            ({"width": "2parsec"}, 0.5, False),
            ({"width": r"nan\linewidth"}, 0.5, False),
        ):
            with self.subTest(metadata=metadata, ratio=ratio):
                errors = validate(document_for(metadata, ratio))
                self.assertEqual(not errors, valid, errors)

        self.assertTrue(validate(document_for(good, math.nan)))
        self.assertTrue(validate(document_for(good, math.inf)))
        self.assertEqual(validate(document_for({"width": r".5\linewidth", "position": "b"}, 0.5, "bottom")), [])
        self.assertEqual(validate(document_for({"width": r".5\linewidth", "position": "c"}, 0.5, "center")), [])
        self.assertTrue(validate(document_for({"width": r".5\linewidth", "position": "t"}, 0.5, "bottom")))

    def test_shared_helpers_validate_raw_dimensions_and_serialize_without_defaulting(self):
        self.assertEqual(
            validate_minipage_metadata({"width": r".4\textwidth", "position": "c"}, ratio=0.4).width.raw,
            r".4\textwidth",
        )
        self.assertEqual(
            serialize_minipage_header({"width": r".4\textwidth", "position": "c"}, ratio=0.4),
            r"[c]{.4\textwidth}",
        )
        for metadata in (
            {"width": r".4\textwidth", "position": ""},
            {"width": r".4\textwidth", "position": "t", "height": ""},
            {"width": r".4\textwidth", "position": "t", "height": "3cm", "inner_position": "b"},
            {"width": "3cm"},
        ):
            with self.subTest(metadata=metadata):
                with self.assertRaises(UnsupportedPresentation):
                    guard_column_presentation({"width": 0.4, "minipage": metadata})

    def test_raw_slots_cannot_inject_additional_optional_arguments_or_close_width(self):
        safe_width = r".4\textwidth"
        for metadata in (
            {"width": safe_width, "position": "t][3cm"},
            {"width": safe_width, "position": "t", "height": "2cm][b"},
            {"width": safe_width + "}ignored"},
        ):
            with self.subTest(metadata=metadata):
                with self.assertRaises(PresentationSyntaxError):
                    validate_minipage_metadata(metadata, ratio=0.4)
                errors = validate(document_for(metadata, ratio=0.4))
                self.assertTrue(errors)

    def test_html_retains_fixed_height_while_docx_emulates_it_flexibly(self):
        fixed_height = document_for({
            "width": r".5\linewidth", "position": "c", "height": "2cm", "inner_position": "t",
        }, valign="center")
        rendered = block_html(fixed_height["content"], figures={})
        self.assertIn('doc-minipage-fixed', rendered)
        self.assertIn('data-minipage-inner-position="t"', rendered)
        # The shared presentation guard remains strict for HTML/PDF, while the
        # DOCX writer deliberately approximates source height with natural row
        # height and applies the inner alignment to the cell content.
        with self.assertRaises(UnsupportedPresentation):
            guard_column_presentation(only_column(fixed_height))
        word = Document()
        add_blocks(word, fixed_height["content"], figures={})
        self.assertEqual(len(word.tables), 1)
        self.assertEqual(word.tables[0].cell(0, 0).vertical_alignment, 0)  # top
        self.assertIsNone(word.tables[0].rows[0].height)
        self.assertEqual(only_column(fixed_height)["minipage"]["height"], "2cm")

        supported = document_for({"width": r".5\textwidth", "position": "b"}, valign="bottom")
        before = block_html(supported["content"], figures={})
        self.assertNotIn('doc-minipage-fixed', before)
        add_blocks(Document(), supported["content"], figures={})

    def test_import_normalization_question_adapter_and_json_keep_nested_metadata(self):
        source, _ = read_field(
            r"\begin{tabular}{c}"
            r"\begin{minipage}[t][2cm][b]{.5\textwidth}\textbf{Caption}\end{minipage}"
            r"\\\end{tabular}"
        )
        expected = first_minipage_metadata(source)
        self.assertEqual(expected, {
            "width": r".5\textwidth", "position": "t", "height": "2cm", "inner_position": "b",
        })

        normalized = _normalize_import_text(source)
        self.assertEqual(first_minipage_metadata(normalized), expected)
        self.assertNotIn("marks", repr(normalized))

        record = {
            "question_type": "oe", "layout_type": "normal",
            "content_doc": source, "solution_doc": {"type": "doc", "content": []}, "options": [],
        }
        imported = _question_record(
            record, FigureStore(),
            {"teacher_id": 1, "subject": "physics", "grade": 12,
             "chapter": None, "lesson": None, "complexity": 1},
            "q-test",
        )
        content = imported["table_question"]["content"]
        self.assertEqual(first_minipage_metadata(content), expected)
        adapted = question_to_rec({"id": 7, "question_type": "oe", "content": content})
        self.assertEqual(first_minipage_metadata(adapted["content_doc"]), expected)
        remap_figure_ids(adapted["content_doc"], {})
        self.assertEqual(first_minipage_metadata(adapted["content_doc"]), expected)
        self.assertEqual(json.loads(json.dumps(adapted["content_doc"])), adapted["content_doc"])


if __name__ == "__main__":
    unittest.main()
