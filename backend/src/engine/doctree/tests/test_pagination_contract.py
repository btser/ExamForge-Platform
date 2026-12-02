"""Contract tests for source-bounded minipage pagination intent (phase 5A)."""
from __future__ import annotations

import copy
import unittest
from dataclasses import FrozenInstanceError

from doctree.pagination import derive_columns_pagination
from doctree.read.tex_presentation import PresentationSyntaxError


def paragraph(text: str, *, font_size=None):
    block = {"type": "paragraph", "content": [{"type": "text", "text": text}]}
    if font_size is not None:
        block["content"][0]["font_size"] = font_size
    return block


def column(content, *, ratio=0.5, minipage=None, valign=None):
    result = {"width": ratio, "content": content}
    if minipage is not None:
        result["minipage"] = minipage
    if valign is not None:
        result["valign"] = valign
    return result


def minipage(width=r".5\textwidth", **metadata):
    return {"width": width, **metadata}


def columns(*items):
    return {"type": "columns", "columns": list(items)}


class PaginationIntentContractTests(unittest.TestCase):
    def test_all_explicit_minipages_request_column_and_row_keep(self):
        node = columns(
            column([paragraph("left body")], minipage=minipage(position="t")),
            column([paragraph("right body")], minipage=minipage(position="b"), valign="bottom"),
        )

        intent = derive_columns_pagination(node)

        self.assertEqual(len(intent.columns), 2)
        self.assertEqual(
            [(item.index, item.source, item.keep_together) for item in intent.columns],
            [(0, "minipage", True), (1, "minipage", True)],
        )
        self.assertTrue(intent.keep_row_together)
        self.assertEqual([item.minipage.position for item in intent.columns], ["t", "b"])

    def test_legacy_columns_and_presentation_lookalikes_do_not_infer_minipage(self):
        # Caption-like text and small-font presentation are content, not source
        # provenance. A legacy columns node without `minipage` stays ordinary flow.
        node = columns(
            column([paragraph("Hình 1: Sơ đồ thí nghiệm", font_size={"name": "footnotesize", "profile": "examforge-article12-v1"})]),
            column([paragraph("Nhiệt độ lúc đầu")]),
        )
        adjacent_caption = paragraph("Bảng. Kết quả thí nghiệm")
        snapshot = copy.deepcopy((node, adjacent_caption))

        intent = derive_columns_pagination(node)

        self.assertEqual([(item.source, item.keep_together) for item in intent.columns],
                         [("flow", False), ("flow", False)])
        self.assertFalse(intent.keep_row_together)
        self.assertEqual((node, adjacent_caption), snapshot)

        # A regular borderless data table is not a minipage-columns node at all.
        regular_table = {"type": "table", "rows": [[{"content": [{"type": "text", "text": "data"}]}]], "borders": "none"}
        with self.assertRaises(PresentationSyntaxError):
            derive_columns_pagination(regular_table)

    def test_mixed_columns_keep_only_explicit_minipage_column(self):
        node = columns(
            column([paragraph("explicit source block")], minipage=minipage()),
            column([paragraph("legacy flow block")]),
        )

        intent = derive_columns_pagination(node)

        self.assertEqual([(item.index, item.source, item.keep_together) for item in intent.columns],
                         [(0, "minipage", True), (1, "flow", False)])
        self.assertFalse(intent.keep_row_together)

    def test_nested_columns_are_assessed_at_their_own_scope(self):
        inner = columns(
            column([paragraph("inner left")], minipage=minipage()),
            column([paragraph("inner right")], minipage=minipage()),
        )
        outer = columns(
            column([paragraph("outer ordinary content"), inner]),
            column([paragraph("outer ordinary sibling")]),
        )

        outer_intent = derive_columns_pagination(outer)
        inner_intent = derive_columns_pagination(inner)

        self.assertEqual([(item.source, item.keep_together) for item in outer_intent.columns],
                         [("flow", False), ("flow", False)])
        self.assertFalse(outer_intent.keep_row_together)
        self.assertEqual([(item.source, item.keep_together) for item in inner_intent.columns],
                         [("minipage", True), ("minipage", True)])
        self.assertTrue(inner_intent.keep_row_together)

    def test_malformed_explicit_metadata_fails_instead_of_falling_back_to_flow(self):
        malformed = (
            {"position": "t"},                         # missing required width
            {"width": r".4\textwidth", "unknown": "x"},
            {"width": r".4\textwidth", "position": "x"},
            {"width": r".4\textwidth"},               # conflicts with column ratio
        )
        for metadata in malformed:
            with self.subTest(metadata=metadata):
                node = columns(column([paragraph("body")], ratio=0.5, minipage=metadata))
                with self.assertRaises(PresentationSyntaxError):
                    derive_columns_pagination(node)

    def test_intent_is_immutable_and_derivation_does_not_mutate_tree(self):
        node = columns(
            column([paragraph("left")], minipage=minipage(position="t", height="2cm")),
            column([paragraph("right")]),
        )
        before = copy.deepcopy(node)

        intent = derive_columns_pagination(node)

        self.assertEqual(node, before)
        self.assertIsInstance(intent.columns, tuple)
        with self.assertRaises(FrozenInstanceError):
            intent.keep_row_together = True
        with self.assertRaises(FrozenInstanceError):
            intent.columns[0].keep_together = False
        # Valid but unsupported geometry remains represented in the intent;
        # later writer capability checks are a separate phase.
        self.assertEqual(intent.columns[0].minipage.height.raw, "2cm")

    def test_invalid_node_shapes_fail_clearly(self):
        for node in (
            None,
            {"type": "paragraph", "content": []},
            {"type": "columns", "columns": []},
            {"type": "columns", "columns": ["not a column"]},
        ):
            with self.subTest(node=node):
                with self.assertRaises(PresentationSyntaxError):
                    derive_columns_pagination(node)


if __name__ == "__main__":
    unittest.main()
