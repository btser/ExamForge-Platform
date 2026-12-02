"""Grouped regressions for estimated image/caption budgets in Word minipages.

These tests validate generated OOXML and the conservative estimator only.
They do not establish that Microsoft Word lays out a candidate without clipping.
"""
from __future__ import annotations

import copy
import io
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt
from lxml import etree
from PIL import Image

from doctree.presentation import UnsupportedPresentation
from doctree.write.docx import (
    _paragraph_property_sources, _paragraph_space_points, add_columns, setup_document,
)
from doctree.write.docx_caption_budget import estimate_caption, fit_image_caption_pair
from doctree.write.docx_images import minipage_image_height_limit
from doctree.write import docx_caption_budget

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "asvg": "http://schemas.microsoft.com/office/drawing/2016/SVG/main",
}


def _text(text, *, marks=(), size="footnotesize"):
    return {
        "type": "text", "text": text, "marks": list(marks),
        "font_size": {"name": size, "profile": "examforge-article12-v1"},
    }


def _caption_pair(text, *, figure_id="probe", marks=(), size="footnotesize"):
    return {"type": "paragraph", "content": [
        {"type": "image_inline", "figure_id": figure_id},
        {"type": "hard_break"},
        _text(text, marks=marks, size=size),
    ]}


def _paragraph(text):
    return {"type": "paragraph", "content": [_text(text)]}


def _layout(right, *, source=True):
    left = {"width": .48, "valign": "top", "content": [_paragraph("Left column")]}
    column = {"width": .48, "valign": "top", "content": right}
    if source:
        left["minipage"] = {"width": r".48\linewidth", "position": "t"}
        column["minipage"] = {"width": r".48\linewidth", "position": "t"}
    return {"type": "columns", "columns": [left, column]}


def _extents(document):
    return [(int(item.get("cx")), int(item.get("cy")))
            for item in document.element.findall(".//wp:inline/wp:extent", NS)]


def _flag(paragraph, name):
    node = paragraph._p.find(f"w:pPr/w:{name}", NS)
    return node is not None and node.get(qn("w:val"), "1") not in ("0", "false", "off")


class MinipageCaptionBudgetTests(unittest.TestCase):
    def _default_run_properties(self, document):
        defaults = document.styles.element.find(qn("w:docDefaults"))
        if defaults is None:
            defaults = etree.SubElement(document.styles.element, qn("w:docDefaults"))
        run_default = defaults.find(qn("w:rPrDefault"))
        if run_default is None:
            run_default = etree.SubElement(defaults, qn("w:rPrDefault"))
        properties = run_default.find(qn("w:rPr"))
        if properties is None:
            properties = etree.SubElement(run_default, qn("w:rPr"))
        return properties

    def _png(self, directory, name="tall.png", size=(1600, 6000)):
        path = Path(directory) / name
        Image.new("RGB", size, "white").save(path)
        return path

    def _render_pair(self, path, caption, *, figure_id="probe", marks=(), size="footnotesize"):
        doc = setup_document(Document())
        source = _layout([_caption_pair(caption, figure_id=figure_id, marks=marks, size=size)])
        original = copy.deepcopy(source)
        figure = {figure_id: {"storage_path": f"/static/images/{Path(path).name}"}}
        with patch("doctree.write.docx._resolve_path", return_value=str(path)):
            add_columns(doc, source, figure)
        self.assertEqual(source, original)
        cell = doc.tables[0].cell(0, 1)
        self.assertEqual(len(cell.paragraphs), 2)
        return doc, cell

    def test_d03_budget_adapts_to_caption_length_and_keeps_actual_shape_proportional(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._png(directory)
            short_doc, short_cell = self._render_pair(path, "Hình 1: Nhiệt độ mẫu nước.")
            long_doc, long_cell = self._render_pair(
                path, "Hình 1: " + "Mô tả kết quả thí nghiệm và nhiệt độ của mẫu nước. " * 8
            )
            short_image, long_image = _extents(short_doc)[0], _extents(long_doc)[0]

            self.assertGreater(short_image[1], long_image[1])
            for image in (short_image, long_image):
                self.assertAlmostEqual(image[0] / image[1], 1600 / 6000, delta=0.0001)
            self.assertTrue(_flag(short_cell.paragraphs[0], "keepNext"))
            self.assertTrue(_flag(short_cell.paragraphs[1], "keepLines"))
            self.assertTrue(_flag(long_cell.paragraphs[0], "keepNext"))
            self.assertTrue(_flag(long_cell.paragraphs[1], "keepLines"))

            # Verify against the actual measured reserve, rather than encoding
            # a fixed 75% reduction as an expected result.
            estimate = estimate_caption(
                long_cell.paragraphs[1],
                int(long_doc.tables[0].cell(0, 1).width.twips),
                _paragraph_space_points, _paragraph_property_sources,
            )
            image_cap = minipage_image_height_limit(
                long_cell.paragraphs[0], _paragraph_space_points, _paragraph_property_sources,
            )
            expected_cap = image_cap - math.ceil(estimate.reserve_pt * 12700)
            self.assertLessEqual(long_image[1], expected_cap)
            self.assertGreater(long_image[1], 0)

    def test_small_002_style_pair_keeps_existing_image_size_and_caption_format(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._png(directory, size=(200, 200))
            doc, cell = self._render_pair(
                path, "Hình 1: Nhiệt độ của các mẫu nước trong quy trình 1",
                marks=("bold", "italic"), size="footnotesize",
            )
            image, = _extents(doc)
            self.assertTrue(_flag(cell.paragraphs[0], "keepNext"))
            self.assertTrue(_flag(cell.paragraphs[1], "keepLines"))
            self.assertAlmostEqual(image[0] / image[1], 1.0, delta=0.0001)
            self.assertEqual(cell.paragraphs[1].runs[0].italic, True)
            self.assertEqual(cell.paragraphs[1].runs[0].bold, True)
            self.assertEqual(cell.paragraphs[1].runs[0].font.size.pt, 10)

            # The caption pair must not force a fit-sized 200px asset to scale.
            control = setup_document(Document())
            with patch("doctree.write.docx._resolve_path", return_value=str(path)):
                add_columns(control, _layout([{"type": "paragraph", "content": [
                    {"type": "image_inline", "figure_id": "probe"}
                ]}]), {"probe": {"storage_path": f"/static/images/{path.name}"}})
            self.assertEqual(image, _extents(control)[0])

    def test_long_caption_flows_without_zero_sized_image_and_estimator_wraps_long_tokens(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._png(directory)
            text = "CAPTION_START " + "X" * 9000 + " CAPTION_END"
            doc, cell = self._render_pair(path, text)
            image, = _extents(doc)
            self.assertFalse(_flag(cell.paragraphs[0], "keepNext"))
            self.assertFalse(_flag(cell.paragraphs[1], "keepLines"))
            self.assertGreater(image[0], 0)
            self.assertGreater(image[1], 0)
            self.assertIn("CAPTION_START", cell.paragraphs[1].text)
            self.assertIn("CAPTION_END", cell.paragraphs[1].text)

            measured = estimate_caption(
                cell.paragraphs[1], int(doc.tables[0].cell(0, 1).width.twips),
                _paragraph_space_points, _paragraph_property_sources,
            )
            self.assertGreater(measured.lines, 2)
            self.assertGreater(measured.reserve_pt, 0)

    def test_d05_tall_image_long_caption_reserves_initial_flow_and_preserves_svg_media(self):
        with tempfile.TemporaryDirectory() as directory:
            png = self._png(directory, size=(1600, 6000))
            svg = Path(directory) / "tall.svg"
            svg_bytes = (b'<svg xmlns="http://www.w3.org/2000/svg" width="1600px" '
                         b'height="6000px" viewBox="0 0 1600 6000">'
                         b'<path d="M0 0h1600v6000H0z"/></svg>')
            svg.write_bytes(svg_bytes)
            doc = setup_document(Document())
            source = _layout([_caption_pair(
                "D05_START " + "Caption dài cần chảy tự nhiên qua nhiều dòng. " * 130
                + " D05_END", figure_id="svg",
            )])
            original = copy.deepcopy(source)
            figures = {"svg": {"storage_path": "/static/images/tall.svg"}}
            with patch("doctree.write.docx._resolve_path", return_value=str(svg)), \
                 patch("doctree.write.docx._resolve_picture_source", return_value=str(png)):
                add_columns(doc, source, figures)
            self.assertEqual(source, original)

            cell = doc.tables[0].cell(0, 1)
            image, = _extents(doc)
            self.assertGreater(image[0], 0)
            self.assertGreater(image[1], 0)
            self.assertFalse(_flag(cell.paragraphs[0], "keepNext"))
            self.assertFalse(_flag(cell.paragraphs[1], "keepLines"))
            self.assertIn("D05_START", cell.paragraphs[1].text)
            self.assertIn("D05_END", cell.paragraphs[1].text)
            svg_blip = doc.element.find(".//asvg:svgBlip", NS)
            self.assertIsNotNone(svg_blip)
            rel_id = svg_blip.get(qn("r:embed"))
            self.assertEqual(doc.part.related_parts[rel_id].blob, svg_bytes)

    def test_estimator_accepts_supported_tnr_faces_and_fails_closed_for_unknown_geometry(self):
        doc = setup_document(Document())
        paragraph = doc.add_paragraph()
        run = paragraph.add_run("Caption thường ")
        run.font.name = "Times New Roman"
        run.font.size = Pt(12)
        run = paragraph.add_run("đậm ")
        run.font.name = "Times New Roman"
        run.font.size = Pt(10)
        run.bold = True
        run = paragraph.add_run("nghiêng")
        run.font.name = "Times New Roman"
        run.font.size = Pt(11)
        run.italic = True
        estimate = estimate_caption(paragraph, 3000, _paragraph_space_points,
                                    _paragraph_property_sources)
        self.assertGreaterEqual(estimate.lines, 1)
        self.assertGreater(estimate.line_height_pt, 0)
        narrow = estimate_caption(paragraph, 1500, _paragraph_space_points,
                                  _paragraph_property_sources)
        self.assertGreater(narrow.lines, estimate.lines)

        # A tab is not estimated as a guessed number of spaces.
        tabbed = doc.add_paragraph()
        tabbed_run = tabbed.add_run("Caption\twith tab")
        tabbed_run.font.name = "Times New Roman"
        tabbed_run.font.size = Pt(10)
        with self.assertRaisesRegex(UnsupportedPresentation, "(?i)(tab|ngắt dòng|cấu trúc)"):
            estimate_caption(tabbed, 3000, _paragraph_space_points,
                             _paragraph_property_sources)

        unknown = doc.add_paragraph()
        unknown_run = unknown.add_run("Unknown family")
        unknown_run.font.name = "A Font Not Bundled With ExamForge"
        unknown_run.font.size = Pt(10)
        with self.assertRaisesRegex(UnsupportedPresentation, "(?i)(font|Times New Roman)"):
            estimate_caption(unknown, 3000, _paragraph_space_points,
                             _paragraph_property_sources)

        superscript = doc.add_paragraph()
        unsupported_run = superscript.add_run("x2")
        unsupported_run.font.name = "Times New Roman"
        unsupported_run.font.size = Pt(10)
        unsupported_run.font.superscript = True
        with self.assertRaisesRegex(UnsupportedPresentation, "(?i)(hình học|biến đổi|chỉ số)"):
            estimate_caption(superscript, 3000, _paragraph_space_points,
                             _paragraph_property_sources)

        scaled = doc.add_paragraph()
        scaled_run = scaled.add_run("Scaled text")
        scaled_run.font.name = "Times New Roman"
        scaled_run.font.size = Pt(10)
        spacing = etree.SubElement(scaled_run._r.get_or_add_rPr(), qn("w:spacing"))
        spacing.set(qn("w:val"), "20")
        with self.assertRaisesRegex(UnsupportedPresentation, "(?i)(spacing|character|hình học)"):
            estimate_caption(scaled, 3000, _paragraph_space_points,
                             _paragraph_property_sources)

        # Directly generated Times New Roman is a supported positive control.
        generated = doc.add_paragraph()
        generated_run = generated.add_run("Generated TNR")
        generated_run.font.name = "Times New Roman"
        generated_run.font.size = Pt(10)
        self.assertGreater(estimate_caption(
            generated, 3000, _paragraph_space_points, _paragraph_property_sources,
        ).lines, 0)

        # Defaults must select the matching bundled face, rather than silently
        # measuring bold/italic text using the regular face.
        for default_marks, expected_face in (
            (("b",), "timesbd.ttf"), (("i",), "timesi.ttf"),
            (("b", "i"), "timesbi.ttf"),
        ):
            with self.subTest(default_marks=default_marks):
                defaults_doc = setup_document(Document())
                default_properties = self._default_run_properties(defaults_doc)
                for mark in default_marks:
                    etree.SubElement(default_properties, qn("w:" + mark))
                default_paragraph = defaults_doc.add_paragraph()
                default_run = default_paragraph.add_run("Inherited face")
                default_run.font.name = "Times New Roman"
                default_run.font.size = Pt(10)
                with patch("doctree.write.docx_caption_budget._strict_font",
                           wraps=docx_caption_budget._strict_font) as strict_font:
                    estimate_caption(default_paragraph, 3000, _paragraph_space_points,
                                     _paragraph_property_sources)
                self.assertEqual(strict_font.call_args.args[0], expected_face)

        # Formatting transforms inherited from docDefaults are geometry too;
        # reject them instead of estimating plain TNR advances.
        for transform, value in (("caps", None), ("position", "2"), ("spacing", "20")):
            with self.subTest(default_transform=transform):
                defaults_doc = setup_document(Document())
                default_properties = self._default_run_properties(defaults_doc)
                node = etree.SubElement(default_properties, qn("w:" + transform))
                if value is not None:
                    node.set(qn("w:val"), value)
                default_paragraph = defaults_doc.add_paragraph()
                default_run = default_paragraph.add_run("Transformed default")
                default_run.font.name = "Times New Roman"
                default_run.font.size = Pt(10)
                with self.assertRaisesRegex(UnsupportedPresentation,
                                            "(?i)(hình học|biến đổi|spacing|position|caps)"):
                    estimate_caption(default_paragraph, 3000, _paragraph_space_points,
                                     _paragraph_property_sources)

        # ascii selects Times New Roman but hAnsi would render a different
        # face in Word. A single-family TNR estimate is therefore unsafe.
        mixed_font_doc = setup_document(Document())
        fonts = etree.SubElement(self._default_run_properties(mixed_font_doc), qn("w:rFonts"))
        fonts.set(qn("w:ascii"), "Times New Roman")
        fonts.set(qn("w:hAnsi"), "Arial")
        mixed_paragraph = mixed_font_doc.add_paragraph()
        # Create a genuine cross-layer fallback: Normal defines only ASCII,
        # while docDefaults supplies a different Unicode/HAnsi family.
        normal_rpr = mixed_paragraph.style.element.get_or_add_rPr()
        normal_fonts = normal_rpr.find(qn("w:rFonts"))
        if normal_fonts is None:
            normal_fonts = etree.SubElement(normal_rpr, qn("w:rFonts"))
        normal_fonts.set(qn("w:ascii"), "Times New Roman")
        normal_fonts.attrib.pop(qn("w:hAnsi"), None)
        mixed_run = mixed_paragraph.add_run("Inherited mixed fonts")
        mixed_run.font.size = Pt(10)
        with self.assertRaisesRegex(UnsupportedPresentation, "(?i)(font|ASCII|Unicode|Times New Roman)"):
            estimate_caption(mixed_paragraph, 3000, _paragraph_space_points,
                             _paragraph_property_sources)

    def test_missing_image_asset_in_source_caption_pair_fails_clearly(self):
        doc = setup_document(Document())
        source = _layout([_caption_pair("Caption whose image is absent")])
        with self.assertRaisesRegex(UnsupportedPresentation, "(?i)(ảnh|hình|image)"):
            add_columns(doc, source, {})
        # A rejected pair rolls back the partially-created layout table.
        self.assertEqual(doc.element.findall(".//w:tbl", NS), [])


if __name__ == "__main__":
    unittest.main()
