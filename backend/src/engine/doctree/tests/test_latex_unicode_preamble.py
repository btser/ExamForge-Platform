"""Contract tests for the Unicode LaTeX export preamble."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from exporters.latex_exporter import get_raw_latex


ROOT = Path(__file__).resolve().parents[5]


class LatexUnicodePreambleTests(unittest.TestCase):
    def test_unicode_export_uses_fontspec_without_direct_vietnam_encoding(self):
        tex = get_raw_latex(
            {}, [], include_header=True, general_info="Hằng số, nhiệt độ, nước, đồng.",
        )

        self.assertIn(r"\usepackage{fontspec}", tex)
        self.assertIn(r"\usepackage{unicode-math}", tex)
        self.assertIn("Hằng số, nhiệt độ, nước, đồng.", tex)
        self.assertNotRegex(tex, r"\\usepackage(?:\[[^]]*\])?\{vietnam\}")

    def test_exam_style_loads_vietnam_only_under_pdftex(self):
        style_path = ROOT / "backend" / "src" / "engine" / "exporters" / "ex_test.sty"
        style = style_path.read_text(encoding="utf-8")
        normalized = re.sub(r"\s+", "", style)

        self.assertIn(r"\RequirePackage{iftex}", normalized)
        conditional = re.search(
            r"\\ifPDFTeX\\RequirePackage\[utf8\]\{vietnam\}\\fi", normalized,
        )
        self.assertIsNotNone(
            conditional,
            "vietnam must remain available to legacy pdfTeX users, scoped by ifPDFTeX",
        )
        self.assertEqual(
            len(re.findall(r"\\RequirePackage(?:\[[^]]*\])?\{vietnam\}", normalized)),
            1,
            "ex_test.sty must not load vietnam unconditionally or more than once",
        )


if __name__ == "__main__":
    unittest.main()
