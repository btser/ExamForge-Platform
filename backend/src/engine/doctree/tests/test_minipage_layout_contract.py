"""Independent tests for 5D1's immutable, source-aware minipage layout intent."""
from __future__ import annotations

import copy
from dataclasses import FrozenInstanceError
import unittest

from doctree.minipage_layout import MinipageBoxIntent, derive_minipage_box_intent
from doctree.presentation import UnsupportedPresentation, guard_column_presentation
from doctree.write.html import block_html


def column(metadata=None, *, width=r".5\linewidth", valign=None):
    value = {"width": 0.5, "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": "sample"}]}
    ]}
    if metadata is not None:
        value["minipage"] = {"width": width, **metadata}
    if valign is not None:
        value["valign"] = valign
    return value


class MinipageLayoutContractTests(unittest.TestCase):
    def test_source_defaults_are_explicit_in_intent_without_changing_legacy_column(self):
        # MiKTeX's installed latex.ltx @iminipage defaults are [c] and [s];
        # when height is omitted, the effective parbox remains natural-height.
        # See E:/Data/MiKTeX/tex/latex/base/latex.ltx, lines 16295-16304.
        absent = column()
        implicit = column({"width": r".5\linewidth"})
        frozen_input = copy.deepcopy(implicit)

        self.assertIsNone(derive_minipage_box_intent(absent))
        intent = derive_minipage_box_intent(implicit)
        self.assertIsInstance(intent, MinipageBoxIntent)
        self.assertEqual(intent.outer_position, "c")
        self.assertEqual(intent.inner_position, "s")
        self.assertIsNone(intent.height_points)
        # Deriving the new semantic contract must not rewrite the old TreeDoc.
        self.assertEqual(implicit, frozen_input)
        self.assertEqual(implicit.get("valign", "top"), "top")

    def test_height_and_inner_position_resolve_independently(self):
        cases = (
            ({"position": "t", "height": "2cm"}, "t", "t"),
            ({"position": "b", "height": "12pt", "inner_position": "c"}, "b", "c"),
            ({"position": "c", "height": "1in", "inner_position": "s"}, "c", "s"),
        )
        for metadata, outer, inner in cases:
            with self.subTest(metadata=metadata):
                item = column(metadata, valign={"t": "top", "b": "bottom", "c": "center"}[outer])
                result = derive_minipage_box_intent(item)
                self.assertEqual((result.outer_position, result.inner_position), (outer, inner))
                self.assertGreater(result.height_points, 0)
                self.assertEqual(result.spec.optional_arguments,
                                 tuple(metadata[key] for key in ("position", "height", "inner_position") if key in metadata))
        self.assertAlmostEqual(derive_minipage_box_intent(column(
            {"position": "t", "height": "2cm"}, valign="top")).height_points, 56.6929, places=3)

    def test_empty_optional_slots_and_context_dependent_or_invalid_heights_fail_explicitly(self):
        invalid = (
            ({"position": ""}, None),
            ({"position": "t", "height": ""}, "top"),
            ({"position": "t", "height": "2cm", "inner_position": ""}, "top"),
            ({"position": "t", "height": "0pt"}, "top"),
            ({"position": "t", "height": "-1mm"}, "top"),
            ({"position": "t", "height": "1em"}, "top"),
            ({"position": "t", "height": "1ex"}, "top"),
            ({"position": "t", "height": r".5\linewidth"}, "top"),
        )
        for metadata, valign in invalid:
            with self.subTest(metadata=metadata):
                item = column(metadata, valign=valign)
                with self.assertRaises(UnsupportedPresentation):
                    derive_minipage_box_intent(item)

    def test_intent_is_immutable_and_existing_export_guards_stay_in_force(self):
        item = column({"position": "t", "height": "2cm"}, valign="top")
        intent = derive_minipage_box_intent(item)
        with self.assertRaises(FrozenInstanceError):
            intent.outer_position = "b"

        # The contract does not mean the existing HTML/Word writers now claim
        # to apply box height or inner alignment. The retained feature remains
        # rejected until each writer gets its own measured mapping.
        with self.assertRaises(UnsupportedPresentation):
            guard_column_presentation(item)
        with self.assertRaises(UnsupportedPresentation):
            block_html([{"type": "columns", "columns": [item]}])

        ordinary = column({"width": r".5\linewidth"})
        guard_column_presentation(ordinary)
        self.assertIn("sample", block_html([{"type": "columns", "columns": [ordinary]}]))

    def test_outer_alignment_must_match_existing_column_alignment(self):
        with self.assertRaises(ValueError):
            derive_minipage_box_intent(column(
                {"position": "b", "height": "1cm"}, valign="top"))


if __name__ == "__main__":
    unittest.main()
