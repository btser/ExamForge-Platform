"""Contract tests for parsing the LaTeX minipage option sequence."""
from __future__ import annotations

import unittest

from doctree.read.tex import BadSource, read_field
from doctree.read.tex_presentation import PresentationSyntaxError, read_minipage_spec
from doctree.schema import validate


def columns(document):
    return [node for node in document["content"] if node.get("type") == "columns"]


class TexMinipageContractTests(unittest.TestCase):
    def test_spec_parser_distinguishes_zero_through_three_balanced_options(self):
        cases = (
            (r"{.5\linewidth}body", (), None, None, None),
            (r"[]{.5\linewidth}body", ("",), None, None, None),
            (r"[t]{.5\linewidth}body", ("t",), "t", None, None),
            (r"[c][3cm]{.5\linewidth}body", ("c", "3cm"), "c", "3cm", None),
            (r"[b][2cm][s]{.35\textwidth}body", ("b", "2cm", "s"), "b", "2cm", "s"),
            (r"[t][][b]{.5\linewidth}body", ("t", "", "b"), "t", "", "b"),
            (r"[b][2cm][c]{.35\textwidth}body", ("b", "2cm", "c"), "b", "2cm", "c"),
        )
        for source, expected_options, position, height_raw, inner_position in cases:
            with self.subTest(source=source):
                spec, end = read_minipage_spec(source)
                self.assertEqual(spec.optional_arguments, expected_options)
                self.assertEqual(spec.position, position)
                self.assertEqual(
                    None if spec.height is None else spec.height.raw,
                    height_raw,
                )
                self.assertEqual(spec.inner_position, inner_position)
                self.assertEqual(source[end:], "body")

    def test_spec_retains_width_reference_and_raw_presentation_dimensions(self):
        line_spec, _ = read_minipage_spec(r"[t][2.5cm][b]{.35\linewidth}body")
        text_spec, _ = read_minipage_spec(r"[c]{.6\textwidth}body")

        self.assertEqual(line_spec.width.raw, r".35\linewidth")
        self.assertEqual(line_spec.width.reference, "linewidth")
        self.assertEqual(line_spec.height.raw, "2.5cm")
        self.assertEqual(line_spec.inner_position, "b")
        self.assertEqual(text_spec.width.raw, r".6\textwidth")
        self.assertEqual(text_spec.width.reference, "textwidth")
        self.assertIsNone(text_spec.height)
        self.assertIsNone(text_spec.inner_position)

        absolute_spec, _ = read_minipage_spec(r"{4.2cm}body")
        self.assertEqual(absolute_spec.width.raw, "4.2cm")
        self.assertEqual(absolute_spec.width.unit, "cm")

    def test_tree_reader_keeps_existing_width_alignment_and_outer_valign_contract(self):
        document, _ = read_field(
            r"\begin{minipage}[b]{.35\textwidth}left content\end{minipage}"
            r"\begin{minipage}[t]{.65\linewidth}\centering centered content\end{minipage}"
        )
        groups = columns(document)
        self.assertEqual(len(groups), 1)
        actual = groups[0]["columns"]
        self.assertEqual([column["width"] for column in actual], [0.35, 0.65])
        self.assertEqual([column["valign"] for column in actual], ["bottom", "top"])
        self.assertEqual([column["align"] for column in actual], ["left", "center"])
        self.assertEqual(validate(document), [])

    def test_tree_reader_retains_raw_missing_and_explicit_empty_presentation_slots(self):
        cases = (
            (r"{.5\linewidth}", {"width": r".5\linewidth"}),
            (r"[]{.5\linewidth}", {"width": r".5\linewidth", "position": ""}),
            (r"[t]{.5\linewidth}", {"width": r".5\linewidth", "position": "t"}),
            (r"[t][][b]{.5\linewidth}", {
                "width": r".5\linewidth", "position": "t", "height": "", "inner_position": "b",
            }),
            (r"[c][3cm]{.5\textwidth}", {
                "width": r".5\textwidth", "position": "c", "height": "3cm",
            }),
            (r"[b][2cm][s]{.35\textwidth}", {
                "width": r".35\textwidth", "position": "b", "height": "2cm", "inner_position": "s",
            }),
        )
        for header, expected in cases:
            source = rf"\begin{{minipage}}{header}content\end{{minipage}}"
            with self.subTest(header=header):
                document, _ = read_field(source)
                actual = columns(document)[0]["columns"][0]
                self.assertEqual(actual["minipage"], expected)
                self.assertEqual(actual["width"], read_minipage_spec(header)[0].width.value)
                self.assertEqual(validate(document), [])

    def test_bad_option_syntax_and_positions_fail_with_targeted_diagnostics(self):
        for source, message in (
            (r"[x]{.5\linewidth}body", "vị trí ngoài"),
            (r"[t][3cm][x]{.5\linewidth}body", "vị trí trong"),
            (r"[t{3cm]{.5\linewidth}body", "thiếu dấu ]"),
            (r"[t][2cm][b][c]{.5\linewidth}body", "nhiều hơn 3"),
        ):
            with self.subTest(source=source):
                with self.assertRaises(PresentationSyntaxError) as raised:
                    read_minipage_spec(source)
                self.assertIn(message, str(raised.exception).lower())

    def test_invalid_widths_do_not_fall_back_to_default_or_coerce_negative_values(self):
        for source in (
            r"{\mystery}body",
            r"{2parsec}body",
            r"{}body",
            r"{0\linewidth}body",
            r"{-0.5\linewidth}body",
        ):
            with self.subTest(source=source):
                with self.assertRaises(PresentationSyntaxError):
                    read_minipage_spec(source)

        for width in (r"\mystery", "2parsec", "", r"0\linewidth", r"-0.5\linewidth"):
            source = rf"\begin{{minipage}}{{{width}}}content\end{{minipage}}"
            with self.subTest(tree_width=width):
                with self.assertRaises(BadSource):
                    read_field(source)

        with self.assertRaises(BadSource) as raised:
            read_field(r"\begin{minipage}{4.2cm}content\end{minipage}")
        self.assertIn("tuyệt đối", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
