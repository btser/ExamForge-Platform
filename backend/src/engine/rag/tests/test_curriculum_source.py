from __future__ import annotations

import unittest

from data.curriculum import DATA
from rag.curriculum import (
    canonical_subject,
    excluded_metadata,
    load_curriculum_data,
    resolve_lesson,
)


class CurriculumSourceTests(unittest.TestCase):
    def test_rag_uses_the_engine_curriculum_object(self) -> None:
        self.assertIs(load_curriculum_data(), DATA)

    def test_subject_aliases_resolve_to_examforge_labels(self) -> None:
        self.assertEqual(canonical_subject("Hoá học"), "Hóa Học")
        self.assertEqual(canonical_subject("Vật lí"), "Vật Lí")
        self.assertEqual(canonical_subject("Sinh học"), "Sinh Học")

    def test_biology_grade_10_and_12_are_excluded(self) -> None:
        for grade in (10, 12):
            with self.subTest(grade=grade):
                self.assertTrue(excluded_metadata({"subject": "Sinh học", "grade": grade}))
        self.assertFalse(excluded_metadata({"subject": "Sinh học", "grade": 11}))
        self.assertFalse(excluded_metadata({"subject": "Toán", "grade": 10}))

    def test_known_examforge_curriculum_identifier_resolves(self) -> None:
        resolved = resolve_lesson({
            "subject": "Toán",
            "grade": 12,
            "chapter_id": "toan12_ch06",
            "lesson_id": "toan12_ch06_l18",
        })
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["subject"], "Toán")
        self.assertEqual(resolved["chapter_id"], "toan12_ch06")
        self.assertEqual(resolved["lesson_id"], "toan12_ch06_l18")


if __name__ == "__main__":
    unittest.main()
