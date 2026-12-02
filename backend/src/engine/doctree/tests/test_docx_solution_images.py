"""DOCX solution images must survive even when they carry no searchable text."""
from __future__ import annotations

import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document

from doctree.write.docx import add_question


PIXEL_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j2ioAAAAASUVORK5CYII="
)


def paragraph(*content):
    return {"type": "paragraph", "content": list(content)}


def image_block(figure_id="solution-image"):
    return {"type": "image", "figure_id": figure_id}


def image_doc(*blocks):
    return {"type": "doc", "content": list(blocks)}


def option(content=None, **extra):
    return {
        "content_doc": image_doc(*(content or [])),
        "is_correct": False,
        **extra,
    }


def question(question_type, solution, options=None):
    return {
        "question_type": question_type,
        "content_doc": image_doc(paragraph({"type": "text", "text": "Prompt"})),
        "options": options or [],
        "solution_doc": solution,
    }


class DocxSolutionImageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.png = Path(self.temp.name) / "pixel.png"
        self.png.write_bytes(base64.b64decode(PIXEL_PNG))
        self.figures = {"solution-image": {"storage_path": "/static/images/pixel.png"}}
        self.resolve_path = patch(
            "doctree.write.docx._resolve_path", return_value=str(self.png)
        )
        self.resolve_path.start()
        self.addCleanup(self.resolve_path.stop)
        self.addCleanup(self.temp.cleanup)

    @staticmethod
    def drawings(document):
        return sum(len(paragraph._p.xpath(".//w:drawing")) for paragraph in document.paragraphs) + sum(
            len(cell._tc.xpath(".//w:drawing"))
            for table in document.tables
            for row in table.rows
            for cell in row.cells
        )

    def test_image_only_solution_is_written_for_mc_tf_and_short_answer(self):
        cases = (
            ("mc", [option(is_correct=True)]),
            ("tf", [option(explaination_doc=image_doc())]),
            ("sa", [option()]),
        )
        for question_type, options in cases:
            with self.subTest(question_type=question_type):
                record = question(question_type, image_doc(image_block()), options)
                document = Document()
                add_question(document, record, 1, self.figures)
                self.assertEqual(self.drawings(document), 1)
                self.assertIn("Lời giải", [p.text for p in document.paragraphs])

    def test_image_only_d_true_false_explanation_keeps_label_before_picture(self):
        options = [option() for _ in range(3)]
        options.append(option(
            explaination_doc=image_doc(image_block()),
            is_correct=True,
        ))
        document = Document()
        add_question(
            document,
            question("tf", image_doc(), options),
            1,
            self.figures,
            show_answers=True,
        )

        self.assertEqual(self.drawings(document), 1)
        visible = [p.text for p in document.paragraphs]
        self.assertIn("d) Đúng. ", visible)
        label_index = visible.index("d) Đúng. ")
        self.assertTrue(
            any(p._p.xpath(".//w:drawing") for p in document.paragraphs[label_index + 1:]),
            "the image-only d) explanation follows its visible answer label",
        )

    def test_nested_image_in_list_table_and_columns_counts_as_solution_content(self):
        nested = image_doc(
            {
                "type": "list",
                "ordered": False,
                "items": [[image_block()]],
            },
            {
                "type": "table",
                "rows": [[{"content": [image_block()]}]],
            },
            {
                "type": "columns",
                "columns": [{"width": 1, "content": [image_block()]}],
            },
        )
        document = Document()
        add_question(document, question("mc", nested, [option(is_correct=True)]), 1, self.figures)

        self.assertEqual(self.drawings(document), 3)

    def test_tf_statuses_cover_missing_empty_text_and_image_explanations(self):
        options = [
            option(is_correct=True),  # explanation field absent
            option(explaination_doc=image_doc()),  # explicitly empty
            option(explaination_doc=image_doc(paragraph(
                {"type": "text", "text": "Reason: "},
                {"type": "math", "tex": "x=1"},
            ))),
            option(explaination_doc=image_doc(image_block())),
        ]
        document = Document()
        math_batch = []
        add_question(
            document,
            question("tf", image_doc(), options),
            1,
            self.figures,
            show_answers=True,
            math_batch=math_batch,
        )

        texts = [p.text for p in document.paragraphs]
        solution_heading = texts.index("Lời giải")
        solution_paragraphs = document.paragraphs[solution_heading + 1:]
        solution_texts = [p.text for p in solution_paragraphs]
        self.assertEqual(solution_texts[:4], [
            "a) Đúng. ",
            "b) Sai. ",
            "c) Sai. Reason: x=1",
            "d) Sai. ",
        ])
        self.assertTrue(solution_paragraphs[4]._p.xpath(".//w:drawing"))
        self.assertEqual(self.drawings(document), 1)
        self.assertEqual([(entry[0], entry[2]) for entry in math_batch], [("inline", "x=1")])

        # Hiding answer markers keeps explanatory content but does not expose
        # correctness or add blank labels for absent/empty explanations.
        hidden = Document()
        hidden_math = []
        add_question(
            hidden,
            question("tf", image_doc(), options),
            1,
            self.figures,
            show_answers=False,
            math_batch=hidden_math,
        )
        hidden_texts = [p.text for p in hidden.paragraphs]
        hidden_heading = hidden_texts.index("Lời giải")
        hidden_solution = hidden.paragraphs[hidden_heading + 1:]
        self.assertEqual([p.text for p in hidden_solution], ["c) Reason: x=1", "d) ", ""])
        self.assertTrue(hidden_solution[-1]._p.xpath(".//w:drawing"))
        self.assertNotIn("Đúng", "\n".join(hidden_texts))
        self.assertNotIn("Sai", "\n".join(hidden_texts))
        self.assertEqual([(entry[0], entry[2]) for entry in hidden_math], [("inline", "x=1")])

    def test_include_solution_false_excludes_solution_images_and_hidden_answers_stay_hidden(self):
        record = question("mc", image_doc(image_block()), [option(is_correct=True)])
        document = Document()
        add_question(
            document,
            record,
            1,
            self.figures,
            show_answers=False,
            include_solution=False,
        )

        self.assertEqual(self.drawings(document), 0)
        visible_text = "\n".join(p.text for p in document.paragraphs)
        self.assertNotIn("Chọn A", visible_text)
        self.assertNotIn("Đúng", visible_text)
        self.assertNotIn("Sai", visible_text)

        # Hiding answer markers does not hide an included image-only solution.
        included = Document()
        add_question(
            included,
            record,
            1,
            self.figures,
            show_answers=False,
            include_solution=True,
        )
        self.assertEqual(self.drawings(included), 1)
        included_text = "\n".join(p.text for p in included.paragraphs)
        self.assertNotIn("Chọn A", included_text)
        self.assertNotIn("Đúng", included_text)
        self.assertNotIn("Sai", included_text)

        tf_record = question("tf", image_doc(), [
            option(is_correct=True, explaination_doc=image_doc()),
            option(is_correct=False),
        ])
        tf_clean = Document()
        add_question(
            tf_clean,
            tf_record,
            1,
            self.figures,
            show_answers=False,
            include_solution=False,
        )
        tf_text = "\n".join(p.text for p in tf_clean.paragraphs)
        self.assertNotIn("Lời giải", tf_text)
        self.assertNotIn("Đúng", tf_text)
        self.assertNotIn("Sai", tf_text)
        self.assertEqual(self.drawings(tf_clean), 0)


if __name__ == "__main__":
    unittest.main()
