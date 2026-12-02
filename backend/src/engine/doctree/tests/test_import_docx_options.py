from __future__ import annotations

import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from doctree import importer
from doctree.importer import import_docx
from doctree.schema import validate


def _text(value: str) -> dict:
    return {"type": "text", "text": value}


def _option_blocks() -> list[dict]:
    """Several valid TreeDoc blocks, including inline math and an image ref."""
    return [
        {"type": "paragraph", "content": [_text("First paragraph: "),
                                             {"type": "math", "tex": "x^2"}]},
        {"type": "paragraph", "content": [_text("Second paragraph survives.")]},
        {"type": "math_block", "tex": "\\frac{1}{2}"},
        {"type": "image", "figure_id": 23, "caption": "Option diagram"},
    ]


def _question(kind: str, *, short_answer: str | None = None) -> dict:
    result = {
        "question_type": kind,
        "content": [{"type": "paragraph", "content": [_text("Question?")]}],
        "options": [
            {"content": _option_blocks(), "is_correct": True},
            {"content": [{"type": "paragraph", "content": [_text("Other")] }],
             "is_correct": False},
        ],
    }
    if short_answer is not None:
        result["short_answer"] = short_answer
    return result


class ImportDocxOptionTreeTests(unittest.TestCase):
    def import_with(self, question: dict) -> dict:
        figures = SimpleNamespace(rows=[{
            "id": 23, "storage_path": "question-figure.png", "img_type": "png",
            "width": 300, "raw_code": None,
        }])
        with (
            patch("doctree.read.answers.read_answer_tables", return_value=[]),
            patch("doctree.read.docx.read_docx",
                  return_value=({"type": "doc", "content": []}, figures)),
            patch("doctree.read.docx.split_questions", return_value=[{"ignored": True}]),
            patch("doctree.read.answers.detect_answers", return_value=[question]),
            patch("doctree.read.answers.check_against_tables", return_value=[]),
            patch("doctree.read.answers.unresolved", return_value=[]),
        ):
            rows = import_docx("fixture.docx", 7, "Biology", 10, "Chapter", "Lesson", 2,
                               "unused-images")
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_multiple_choice_preserves_complete_valid_tree_and_image_mapping(self):
        expected = _option_blocks()
        row = self.import_with(_question("mc"))

        self.assertEqual(row["table_details"]["target_table"], "q_choice_details")
        self.assertEqual(row["table_details"]["records"][0]["content"],
                         {"type": "doc", "content": expected})
        self.assertTrue(row["table_details"]["records"][0]["is_correct"])
        self.assertFalse(row["table_details"]["records"][1]["is_correct"])
        self.assertEqual([image["id"] for image in row["table_images"]], [23])
        tree = row["table_details"]["records"][0]["content"]
        self.assertEqual(validate(tree, {image["id"] for image in row["table_images"]}), [])

    def test_true_false_keeps_same_option_tree_and_detail_table(self):
        expected = _option_blocks()
        row = self.import_with(_question("tf"))

        self.assertEqual(row["table_details"]["target_table"], "q_truefalse_details")
        self.assertEqual(row["table_details"]["records"][0]["content"]["content"], expected)
        self.assertTrue(row["table_details"]["records"][0]["is_correct"])
        self.assertEqual(validate(row["table_details"]["records"][0]["content"], {23}), [])

    def test_short_answer_remains_plain_text_not_a_tree(self):
        row = self.import_with(_question("sa", short_answer="42"))

        self.assertEqual(row["table_details"]["target_table"], "q_shortans_details")
        self.assertEqual(row["table_details"]["records"], [
            {"order_index": 0, "is_shufflable": True, "content": "42"}
        ])

    def test_real_small_docx_options_are_valid_tree_documents(self):
        try:
            from docx import Document
        except ImportError:
            self.skipTest("python-docx is not installed in this test environment")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "choices.docx"
            document = Document()
            document.add_paragraph("Câu 1: Choose the correct answer.")
            document.add_paragraph("A. First option with x")
            document.add_paragraph("B. Second option with y")
            document.save(path)

            # The real DOCX reader, splitter, answer detector, importer, and
            # TreeDoc validator run; only optional equation extraction is stubbed.
            with (
                patch("doctree.read.docx.mathtype.convert_docx_equations", return_value={}),
                patch("doctree.importer.print", create=True),
            ):
                rows = import_docx(str(path), 7, "Biology", 10, "Chapter", "Lesson", 2,
                                   str(Path(directory) / "images"))

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["table_details"]["target_table"], "q_choice_details")
        self.assertEqual(len(row["table_details"]["records"]), 2)
        for detail in row["table_details"]["records"]:
            with self.subTest(detail=detail):
                self.assertEqual(detail["content"]["type"], "doc")
                self.assertTrue(detail["content"]["content"])
                self.assertEqual(validate(detail["content"], set()), [])

    def test_real_docx_answer_formatting_detected_then_removed_from_preview(self):
        try:
            from docx import Document
            from docx.enum.text import WD_COLOR_INDEX
            from docx.shared import RGBColor
        except ImportError:
            self.skipTest("python-docx is not installed in this test environment")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "formatted-choice.docx"
            document = Document()
            prompt = document.add_paragraph()
            prompt_run = prompt.add_run("Câu 1: Choose the correct answer.")
            prompt_run.bold = True

            correct = document.add_paragraph()
            correct.add_run("A. ")
            marked = correct.add_run("Correct ")
            marked.bold = True
            marked.italic = True
            marked.underline = True
            marked.font.highlight_color = WD_COLOR_INDEX.YELLOW
            marked.font.color.rgb = RGBColor(0x12, 0x34, 0x56)
            correct.add_run("Na")
            subscript = correct.add_run("2")
            subscript.font.subscript = True
            correct.add_run("CO3")

            document.add_paragraph("B. Incorrect option")
            document.save(path)
            before = hashlib.sha256(path.read_bytes()).hexdigest()

            with (
                patch("doctree.read.docx.mathtype.convert_docx_equations", return_value={}),
                patch("doctree.importer.print", create=True),
            ):
                rows = import_docx(str(path), 7, "Biology", 10, "Chapter", "Lesson", 2,
                                   str(Path(directory) / "images"))

            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before,
                             "import must not rewrite the source DOCX")

        self.assertEqual(len(rows), 1)
        details = rows[0]["table_details"]["records"]
        self.assertEqual([record["is_correct"] for record in details], [True, False],
                         "answer detection must inspect source styling before normalization")
        self.assertNotIn("marks", rows[0]["table_question"]["content"]["content"][0]["content"][0])
        correct_tree = details[0]["content"]
        texts = [node for block in correct_tree["content"] if block["type"] == "paragraph"
                 for node in block["content"] if node["type"] == "text"]
        correct_text = next(node for node in texts if node["text"] == "Correct ")
        self.assertNotIn("marks", correct_text)
        self.assertNotIn("color", correct_text)
        script = next(node for node in texts if node["text"] == "2")
        self.assertEqual(script.get("marks"), ["subscript"])
        self.assertEqual(validate(correct_tree), [])

    def test_normalization_preserves_semantic_nodes_nested_structure_and_source(self):
        styled = {"type": "text", "text": "Na", "marks": [
            "bold", "italic", "underline", "highlight", "subscript",
        ], "color": "#123456"}
        source = {"type": "doc", "content": [
            {"type": "paragraph", "align": "center", "content": [
                styled,
                {"type": "text", "text": "3", "marks": ["superscript"]},
                {"type": "math", "tex": "\\mathrm{CO}_3"},
                {"type": "image_inline", "figure_id": 23},
            ]},
            {"type": "math_block", "tex": "x^2"},
            {"type": "image", "figure_id": 23, "caption": "Figure"},
            {"type": "table", "align": ["l"], "rows": [[{"content": [
                {"type": "text", "text": "outer", "marks": ["bold"]},
                {"type": "table", "rows": [[{"content": [
                    {"type": "text", "text": "inner", "marks": ["italic"]},
                ]}]]},
            ]}]]},
            {"type": "list", "ordered": True, "items": [
                [{"type": "paragraph", "content": [
                    {"type": "text", "text": "listed", "marks": ["underline"]},
                ]}],
            ]},
        ]}
        original = copy.deepcopy(source)
        rec = {
            "question_type": "mc", "layout_type": "normal", "content_doc": source,
            "solution_doc": {"type": "doc", "content": [
                {"type": "paragraph", "content": [
                    {"type": "text", "text": "solution", "marks": ["highlight"]},
                ]},
            ]},
            "options": [{"order_index": 0, "is_correct": True, "content_doc": source,
                         "explaination_doc": source}],
        }
        rec_before = copy.deepcopy(rec)
        figures = SimpleNamespace(rows=[{
            "id": 23, "storage_path": "diagram.png", "img_type": "png",
            "width": 0.5, "raw_code": None,
        }])
        context = {"teacher_id": 7, "subject": "Biology", "grade": 10,
                   "chapter": "Chapter", "lesson": "Lesson", "complexity": 2}

        row = importer._question_record(rec, figures, context, "draft")

        self.assertEqual(source, original)
        self.assertEqual(rec, rec_before)
        self.assertEqual(validate(source, {23}), [])
        normalized = row["table_question"]["content"]
        paragraph = normalized["content"][0]
        self.assertEqual(paragraph["align"], "center")
        self.assertEqual(paragraph["content"][0]["text"], "Na")
        self.assertEqual(paragraph["content"][0]["marks"], ["subscript"])
        self.assertNotIn("color", paragraph["content"][0])
        self.assertEqual(paragraph["content"][1], {"type": "text", "text": "3",
                                                    "marks": ["superscript"]})
        self.assertEqual(paragraph["content"][2], {"type": "math", "tex": "\\mathrm{CO}_3"})
        self.assertEqual(paragraph["content"][3], {"type": "image_inline", "figure_id": 23})
        self.assertEqual(normalized["content"][1], {"type": "math_block", "tex": "x^2"})
        self.assertEqual(normalized["content"][2], {"type": "image", "figure_id": 23,
                                                      "caption": "Figure"})
        table = normalized["content"][3]
        self.assertEqual(table["align"], ["l"])
        self.assertEqual(table["rows"][0][0]["content"][0],
                         {"type": "text", "text": "outer"})
        self.assertEqual(table["rows"][0][0]["content"][1]["rows"][0][0]["content"][0],
                         {"type": "text", "text": "inner"})
        listed = normalized["content"][4]["items"][0][0]["content"][0]
        self.assertEqual(listed, {"type": "text", "text": "listed"})
        self.assertEqual(validate(normalized, {23}), [])
        self.assertEqual(row["table_details"]["records"][0]["explaination"]["content"][0]["content"][0],
                         {"type": "text", "text": "Na", "marks": ["subscript"]})
        self.assertEqual(row["table_images"], [{"id": 23, "storage_path": "diagram.png",
                                                "img_type": "png", "width": 0.5, "raw_code": None}])

    def test_tex_import_path_uses_same_normalization_without_external_tools(self):
        styled = {"type": "text", "text": "answer", "marks": ["bold", "underline"]}
        rec = {
            "question_type": "mc", "layout_type": "normal",
            "content_doc": {"type": "doc", "content": [
                {"type": "paragraph", "content": [styled]},
            ]},
            "solution_doc": {"type": "doc", "content": []},
            "options": [{"order_index": 0, "is_correct": True,
                         "content_doc": {"type": "doc", "content": [
                             {"type": "paragraph", "content": [styled]},
                         ]}}],
        }
        original = copy.deepcopy(rec)
        with (
            patch("doctree.importer.parse_visuals", side_effect=lambda block, *_: ([], block)),
            patch("doctree.importer.read_tex_block", return_value=([rec], None)),
        ):
            rows = importer.import_block(r"\begin{ex}fixture\end{ex}", {
                "teacher_id": 7, "subject": "Biology", "grade": 10,
                "chapter": "Chapter", "lesson": "Lesson", "complexity": 2,
            }, "fixture.tex", "unused-images")

        self.assertEqual(rec, original)
        output = rows[0]
        self.assertNotIn("marks", output["table_question"]["content"]["content"][0]["content"][0])
        self.assertNotIn("marks", output["table_details"]["records"][0]["content"]["content"][0]["content"][0])
        self.assertTrue(output["table_details"]["records"][0]["is_correct"])


if __name__ == "__main__":
    unittest.main()
