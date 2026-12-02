"""Word-only source scope checks; no Word/MathType native automation."""
from __future__ import annotations

import copy
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from docx.shared import Pt
from lxml import etree
from PIL import Image

from doctree.presentation import UnsupportedPresentation
from doctree.write.docx import (
    IMAGE_REFERENCE_WIDTH_IN, _paragraph_property_sources, _paragraph_space_points,
    add_blocks, add_columns, add_inline, setup_document,
)
from doctree.write.docx_images import minipage_image_height_limit
from doctree.write.docx_minipage_frames import build_candidate
from doctree.write.table_reflow import REGISTRY, capture_table_layouts, reflow_docx_tables

NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
      "o": "urn:schemas-microsoft-com:office:office", "v": "urn:schemas-microsoft-com:vml",
      "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
      "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
      "asvg": "http://schemas.microsoft.com/office/drawing/2016/SVG/main"}


def paragraph(text):
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


def column(content, source=True):
    value = {"width": .48, "valign": "top", "content": content}
    if source:
        value["minipage"] = {"width": r".48\linewidth", "position": "t"}
    return value


def layout(left=None, right=None, *, sources=(True, True)):
    return {"type": "columns", "columns": [
        column(left or [paragraph("Left")], sources[0]),
        column(right or [paragraph("Right")], sources[1]),
    ]}


def data_table():
    return {"type": "table", "rows": [[{"content": [{"type": "text", "text": "Value"}]}]]}


def image_block(figure_id="probe"):
    return {"type": "paragraph", "content": [{"type": "image_inline", "figure_id": figure_id}]}


def image_caption_paragraph(figure_id="probe", caption="Hình 1: Caption"):
    """The 002 source shape: image, source hard break, then caption text."""
    return {"type": "paragraph", "content": [
        {"type": "image_inline", "figure_id": figure_id},
        {"type": "hard_break"},
        {"type": "text", "text": caption,
         "font_size": {"name": "footnotesize", "profile": "examforge-article12-v1"}},
    ]}


def picture_extents(document):
    return [(int(node.get("cx")), int(node.get("cy")))
            for node in document.element.findall(".//wp:inline/wp:extent", NS)]


def usable_page_height_emu(document):
    return min(section.page_height - section.top_margin - section.bottom_margin
               for section in document.sections)


def serialize_document(document, batch, equation_format="omml"):
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


def cell_lines(prefix, count):
    result = []
    for index in range(count):
        if index:
            result.append({"type": "hard_break"})
        result.append({"type": "text", "text": f"{prefix} {index}"})
    return result


def enabled(element, path):
    flag = element.find(path, NS)
    return flag is not None and flag.get(qn("w:val"), "1") not in ("0", "false", "off")


class WordMinipagePaginationTests(unittest.TestCase):
    def test_source_layout_row_explicitly_flows_and_external_content_stays_outside(self):
        doc = setup_document(Document())
        before = doc.add_paragraph("Before")
        before_xml = etree.tostring(before._p)
        node = layout([data_table(), paragraph("Caption-L")], [paragraph("Figure-R"), paragraph("Caption-R")])
        frozen = copy.deepcopy(node)
        add_columns(doc, node, {})
        after = doc.add_paragraph("Hình outside scope")
        parent = doc.tables[0]
        parent_flag = parent._tbl.find("w:tr/w:trPr/w:cantSplit", NS)
        self.assertIsNotNone(parent_flag)
        self.assertEqual(parent_flag.get(qn("w:val")), "0")
        self.assertEqual(len(doc.element.findall(".//w:cantSplit", NS)), 1)
        self.assertFalse(enabled(parent.cell(0, 0).tables[0]._tbl, "w:tr/w:trPr/w:cantSplit"))
        self.assertEqual(etree.tostring(before._p), before_xml)
        self.assertIsNone(after._p.pPr)
        self.assertEqual(len(doc.element.findall(".//w:keepNext", NS)), 0)

        # A vertically merged cell covers both rows. Its paragraph floor must
        # not be charged in addition to the second row's parallel content.
        merged = {"type": "table", "rows": [
            [{"rowspan": 2, "content": cell_lines("Span line", 50)},
             {"content": cell_lines("Side line", 25)}],
            [{"content": cell_lines("Side line", 25)}],
        ]}
        merged_doc = setup_document(Document())
        add_columns(merged_doc, layout([merged]), {})
        merged_table = merged_doc.tables[0].cell(0, 0).tables[0]
        self.assertEqual(len([p for p in merged_table.cell(0, 0).paragraphs if p.text]), 50)
        self.assertEqual(len([p for p in merged_table.cell(1, 1).paragraphs if p.text]), 25)
        self.assertEqual(len(doc.element.findall(".//w:keepLines", NS)), 0)
        self.assertEqual(len(doc.element.findall(".//w:trHeight[@w:hRule='exact']", NS)), 0)
        self.assertEqual(node, frozen)

    def test_legacy_and_nested_intents_do_not_promote_keep_to_other_tables(self):
        doc = setup_document(Document())
        add_blocks(doc, [data_table(), layout([paragraph("Hình 1: caption-like")], sources=(False, False))], {})
        self.assertEqual(len(doc.element.findall(".//w:cantSplit", NS)), 0)
        nested = layout([layout()], sources=(False, False))
        add_columns(doc, nested, {})
        self.assertFalse(enabled(doc.tables[-1]._tbl, "w:tr/w:trPr/w:cantSplit"))
        self.assertEqual(len(doc.element.findall(".//w:cantSplit", NS)), 1)
        nested_flag = doc.tables[-1].cell(0, 0).tables[0]._tbl.find(
            "w:tr/w:trPr/w:cantSplit", NS)
        self.assertIsNotNone(nested_flag)
        self.assertEqual(nested_flag.get(qn("w:val")), "0")
        self.assertEqual(len(doc.element.findall(".//w:keepNext", NS)), 0)

    def test_mixed_keep_and_flow_still_rejects_but_natural_minipage_writes(self):
        mixed = layout(sources=(True, False))
        mixed["columns"][0]["minipage"].update(height="2cm", inner_position="t")
        doc = setup_document(Document())
        before = etree.tostring(doc.element.body)
        with self.assertRaises(UnsupportedPresentation):
            add_columns(doc, mixed, {})
        self.assertEqual(etree.tostring(doc.element.body), before)
        self.assertFalse(getattr(doc.part, REGISTRY, []))

        # Natural and fixed-height source minipages both use Word's natural
        # row height and explicitly allow the layout row to continue across pages.
        natural = setup_document(Document())
        add_columns(natural, layout(), {})
        self.assertEqual(len(natural.tables), 1)
        self.assertIsNone(natural.tables[0].rows[0].height)
        natural_flag = natural.tables[0]._tbl.find("w:tr/w:trPr/w:cantSplit", NS)
        self.assertIsNotNone(natural_flag)
        self.assertEqual(natural_flag.get(qn("w:val")), "0")

    def test_known_oversized_plain_content_flows_without_losing_body_or_batch(self):
        doc = setup_document(Document())
        doc.add_paragraph("Existing")
        before = etree.tostring(doc.element.body)
        batch = [("sentinel", None, "x=1")]
        left = [paragraph(f"TALL-CONTENT-{i:03}: Nội dung trong khối cao hơn trang.") for i in range(75)]
        left.insert(0, {"type": "paragraph", "content": [{"type": "math", "tex": "x=1"}]})
        add_columns(doc, layout(left), {}, batch)
        self.assertNotEqual(etree.tostring(doc.element.body), before)
        self.assertEqual(len(doc.tables), 1)
        # The height estimate is a lower bound. A row known to exceed the
        # usable page height may flow across pages instead of being rejected
        # or kept as one unbreakable Word row.
        self.assertFalse(enabled(doc.tables[0]._tbl, "w:tr/w:trPr/w:cantSplit"))
        cell_paragraphs = doc.tables[0].cell(0, 0).paragraphs
        self.assertEqual(sum(p.text.startswith("TALL-CONTENT-") for p in cell_paragraphs), 75)
        self.assertTrue(any("x=1" in p.text for p in cell_paragraphs))
        self.assertEqual(batch[0], ("sentinel", None, "x=1"))
        self.assertEqual(len(batch), 2)
        self.assertTrue(getattr(doc.part, REGISTRY, []))

        # Unmeasurable text geometry does not affect the flow policy: the
        # qualifying source row still explicitly allows pagination.
        unknown = setup_document(Document())
        unknown.styles["Normal"].font.name = "Unknown Test Font"
        add_columns(unknown, layout(left), {})
        unknown_flag = unknown.tables[0]._tbl.find("w:tr/w:trPr/w:cantSplit", NS)
        self.assertIsNotNone(unknown_flag)
        self.assertEqual(unknown_flag.get(qn("w:val")), "0")

    def test_nested_unsupported_minipage_metadata_rolls_back_and_scope_does_not_leak(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tall.png"
            Image.new("RGB", (1600, 6000), "white").save(path)
            doc = setup_document(Document())
            doc.add_paragraph("Existing")
            before = etree.tostring(doc.element.body)
            batch = [("sentinel", None, "x=1")]
            unsupported = layout([paragraph("nested")])
            unsupported["columns"][0]["minipage"]["width"] = "5cm"
            nested = layout([unsupported])
            node = layout([{"type": "paragraph", "content": [
                {"type": "image_inline", "figure_id": "tall"}]}, nested])
            with patch("doctree.write.docx._resolve_path", return_value=str(path)), \
                 self.assertRaises(UnsupportedPresentation):
                add_columns(doc, node, {"tall": {"storage_path": "/static/images/tall.png"}}, batch)
            self.assertEqual(etree.tostring(doc.element.body), before)
            self.assertEqual(batch, [("sentinel", None, "x=1")])
            self.assertFalse(getattr(doc.part, REGISTRY, []))

            # A failed nested render must reset the minipage-only image scope.
            # An ordinary body image still uses its unscaled native raster size.
            from doctree.write.docx import _write_option_body
            outside = doc.add_paragraph()
            with patch("doctree.write.docx._resolve_path", return_value=str(path)):
                add_inline(outside, [{"type": "image_inline", "figure_id": "tall"}],
                           {"tall": {"storage_path": "/static/images/tall.png"}})
                _write_option_body(doc.add_paragraph(),
                    {"content_doc": {"content": [{"type": "image", "figure_id": "tall"}]}},
                    {"tall": {"storage_path": "/static/images/tall.png"}})
            extent = doc.element.find(".//wp:inline/wp:extent", {
                "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"})
            self.assertIsNotNone(extent)
            control = setup_document(Document())
            with patch("doctree.write.docx._resolve_path", return_value=str(path)):
                add_inline(control.add_paragraph(), [{"type": "image_inline", "figure_id": "tall"}],
                           {"tall": {"storage_path": "/static/images/tall.png"}})
            control_extent = control.element.find(".//wp:inline/wp:extent", {
                "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"})
            self.assertEqual((extent.get("cx"), extent.get("cy")),
                             (control_extent.get("cx"), control_extent.get("cy")))

    def test_minipage_raster_images_scale_proportionally_for_page_and_cell_bounds(self):
        with tempfile.TemporaryDirectory() as directory:
            tall = Path(directory) / "tall.png"
            wide = Path(directory) / "wide.png"
            Image.new("RGB", (1600, 6000), "white").save(tall)
            Image.new("RGB", (4000, 100), "white").save(wide)

            # An unset raster width starts at its native image dimensions. The
            # page-height bound dominates after the cell width bound, and the
            # resulting dimensions must preserve the source aspect ratio.
            doc = setup_document(Document())
            with patch("doctree.write.docx._resolve_path", return_value=str(tall)):
                add_columns(doc, layout([image_block()]),
                            {"probe": {"storage_path": "/static/images/tall.png"}})
            cx, cy = picture_extents(doc)[0]
            self.assertLess(cy, round(6000 / 72 * 914400))
            self.assertLess(cx, round(1600 / 72 * 914400))
            self.assertLessEqual(cy, usable_page_height_emu(doc))
            self.assertAlmostEqual(cx / cy, 1600 / 6000, delta=0.0001)

            # Explicit source width is still honored subject to the containing
            # minipage cell. A very wide raster is reduced proportionally by
            # the cell-width limit; height remains below the page budget.
            explicit = setup_document(Document())
            with patch("doctree.write.docx._resolve_path", return_value=str(wide)):
                add_columns(explicit, layout([image_block()]),
                            {"probe": {"storage_path": "/static/images/wide.png", "width": .98}})
            wx, wy = picture_extents(explicit)[0]
            self.assertLess(wx, round(IMAGE_REFERENCE_WIDTH_IN * .98 * 914400))
            self.assertAlmostEqual(wx / wy, 4000 / 100, delta=0.1)
            self.assertLessEqual(wy, usable_page_height_emu(explicit))

    def test_image_scope_inherits_through_nested_subtree_but_not_body_or_options(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tall.png"
            Image.new("RGB", (1600, 6000), "white").save(path)
            figures = {"probe": {"storage_path": "/static/images/tall.png"}}
            nested = layout([image_block()], sources=(False, False))
            outer = layout([nested])
            doc = setup_document(Document())
            with patch("doctree.write.docx._resolve_path", return_value=str(path)):
                add_columns(doc, outer, figures)
                nested_extent = picture_extents(doc)[0]
                # Body images remain native-size; only explicit minipage
                # descendants inherit the image bound. Options remain outside
                # the scope too, even though their writer receives host=None.
                add_inline(doc.add_paragraph(), [{"type": "image_inline", "figure_id": "probe"}], figures)
                from doctree.write.docx import _write_option_body
                _write_option_body(doc.add_paragraph(),
                    {"content_doc": {"content": [{"type": "image", "figure_id": "probe"}]}}, figures)
            extents = picture_extents(doc)
            self.assertEqual(extents[2], extents[1])
            self.assertGreater(extents[1][1], usable_page_height_emu(doc))
            self.assertLess(nested_extent[1], extents[1][1])
            self.assertAlmostEqual(nested_extent[0] / nested_extent[1], 1600 / 6000, delta=0.0001)

    def test_svg_fallback_preserves_attached_svg_and_scaled_shape_geometry(self):
        with tempfile.TemporaryDirectory() as directory:
            raster = Path(directory) / "fallback.png"
            vector = Path(directory) / "figure.svg"
            Image.new("RGB", (1600, 6000), "white").save(raster)
            vector.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1600px" height="6000px" '
                'viewBox="0 0 1600 6000"><path d="M0 0h1600v6000H0z"/></svg>',
                encoding="utf-8",
            )
            doc = setup_document(Document())
            with patch("doctree.write.docx._resolve_path", return_value=str(vector)), \
                 patch("doctree.write.docx._resolve_picture_source", return_value=str(raster)):
                add_columns(doc, layout([image_block()]),
                            {"probe": {"storage_path": "/static/images/figure.svg"}})
            inline = doc.element.find(".//wp:inline", NS)
            extent = inline.find("wp:extent", NS)
            self.assertAlmostEqual(int(extent.get("cx")) / int(extent.get("cy")),
                                   1600 / 6000, delta=0.0001)
            svg_blip = inline.find(".//asvg:svgBlip", NS)
            self.assertIsNotNone(svg_blip)
            self.assertEqual(doc.part.related_parts[svg_blip.get(qn("r:embed"))].blob,
                             vector.read_bytes())

    def test_image_budget_accounts_for_inherited_baseline_and_rejects_unknown_cell_margin_units(self):
        doc = setup_document(Document())
        table = doc.add_table(rows=1, cols=1)
        cell = table.cell(0, 0)
        paragraph = cell.paragraphs[0]
        base = minipage_image_height_limit(paragraph, _paragraph_space_points,
                                           _paragraph_property_sources)

        # Explicit vertical cell padding consumes the same finite page budget
        # as a baseline. The amount is measured from the direct cell metadata.
        tc_pr = cell._tc.get_or_add_tcPr()
        margins = etree.SubElement(tc_pr, qn("w:tcMar"))
        for edge in ("top", "bottom"):
            margin = etree.SubElement(margins, qn("w:" + edge))
            margin.set(qn("w:w"), "720")
            margin.set(qn("w:type"), "dxa")
        padded = minipage_image_height_limit(paragraph, _paragraph_space_points,
                                             _paragraph_property_sources)
        self.assertEqual(base - padded, 1440 * 635)

        paragraph.add_run("large baseline").font.size = Pt(36)
        large_baseline = minipage_image_height_limit(paragraph, _paragraph_space_points,
                                                     _paragraph_property_sources)
        self.assertLess(large_baseline, padded)

        margins.find(qn("w:top")).set(qn("w:type"), "pct")
        with self.assertRaisesRegex(UnsupportedPresentation, "(?i)(đơn vị twip|lề dọc)"):
            minipage_image_height_limit(paragraph, _paragraph_space_points,
                                        _paragraph_property_sources)

        # A fixed line height can clip an inline image independently of the
        # available page budget, so this case must fail closed.
        exact_doc = setup_document(Document())
        exact_p = exact_doc.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0]
        exact_p.paragraph_format.line_spacing = Pt(12)
        with self.assertRaisesRegex(UnsupportedPresentation, "(?i)(chiều cao dòng cố định|cắt)"):
            minipage_image_height_limit(exact_p, _paragraph_space_points,
                                        _paragraph_property_sources)

        # With no explicit table style on the table, Word inherits its default
        # table style's tblCellMar. The budget must subtract both vertical
        # paddings rather than treating that inherited geometry as zero.
        inherited_doc = setup_document(Document())
        inherited_table = inherited_doc.add_table(rows=1, cols=1)
        inherited_p = inherited_table.cell(0, 0).paragraphs[0]
        self.assertIsNone(inherited_table._tbl.tblPr.find(qn("w:tblStyle")))
        default_style = next(style for style in inherited_doc.styles
                             if style.type == WD_STYLE_TYPE.TABLE
                             and style.element.get(qn("w:default")) in ("1", "true", "on"))
        default_cell_margins = default_style.element.find(qn("w:tblPr")).find(qn("w:tblCellMar"))
        for edge in ("top", "bottom"):
            margin = default_cell_margins.find(qn("w:" + edge))
            margin.set(qn("w:w"), "720")
            margin.set(qn("w:type"), "dxa")
        no_style_padding = minipage_image_height_limit(inherited_p, _paragraph_space_points,
                                                       _paragraph_property_sources)
        self.assertEqual(base - no_style_padding, 1440 * 635)

        # Conditional table-style cell geometry depends on row/cell position;
        # reject it rather than silently ignoring a first-row override.
        conditional_doc = setup_document(Document())
        conditional_table = conditional_doc.add_table(rows=1, cols=1)
        conditional_p = conditional_table.cell(0, 0).paragraphs[0]
        conditional_style = conditional_doc.styles.add_style("ConditionalVertical", WD_STYLE_TYPE.TABLE)
        style_pr = etree.SubElement(conditional_style.element, qn("w:tblStylePr"))
        style_pr.set(qn("w:type"), "firstRow")
        tc_pr = etree.SubElement(style_pr, qn("w:tcPr"))
        style_margins = etree.SubElement(tc_pr, qn("w:tcMar"))
        etree.SubElement(style_margins, qn("w:top"))
        table_style = etree.Element(qn("w:tblStyle"))
        table_style.set(qn("w:val"), conditional_style.style_id)
        conditional_table._tbl.tblPr.insert(0, table_style)
        with self.assertRaisesRegex(UnsupportedPresentation, "(?i)(style ô bảng|viền dọc|lề dọc)"):
            minipage_image_height_limit(conditional_p, _paragraph_space_points,
                                        _paragraph_property_sources)

    def test_exact_qa_image_dimensions_bypass_flexible_clamp(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tall.png"
            Image.new("RGB", (1600, 6000), "white").save(path)
            control = setup_document(Document())
            figures = {"probe": {"storage_path": "/static/images/tall.png"}}
            with patch("doctree.write.docx._resolve_path", return_value=str(path)):
                add_inline(control.add_paragraph(), [{"type": "image_inline", "figure_id": "probe"}], figures)
            source_column = column([image_block()])
            source_column["valign"] = "center"
            source_column["minipage"].update(position="c", height="1cm", inner_position="t")
            right_column = column([paragraph("right")])
            right_column["valign"] = "center"
            right_column["minipage"]["position"] = "c"
            exact_layout = {"type": "columns", "columns": [source_column, right_column]}
            source = [{"type": "doc", "content": [exact_layout]}]
            with patch("doctree.write.docx._resolve_path", return_value=str(path)), \
                 patch("doctree.write.docx_minipage_frames.finalize_math_document",
                       side_effect=serialize_document), \
                 patch("doctree.write.docx_minipage_frames.embed_document_fonts", side_effect=lambda data: data):
                artifact = build_candidate(source, figures)
            exact_doc = Document(io.BytesIO(artifact.docx_bytes))
            self.assertEqual(picture_extents(exact_doc), picture_extents(control))

    def test_ole_width_reflow_preserves_explicit_flow_flags_and_embedded_payloads(self):
        doc = setup_document(Document())
        add_columns(doc, layout([data_table(), paragraph("Caption-L")]), {})
        plans = capture_table_layouts(doc)
        stream = io.BytesIO()
        doc.save(stream)
        with zipfile.ZipFile(io.BytesIO(stream.getvalue())) as original:
            xml = etree.fromstring(original.read("word/document.xml"))
            p = xml.find(".//w:tc/w:p", NS)
            run = etree.SubElement(p, qn("w:r"))
            obj = etree.SubElement(run, qn("w:object"))
            shape = etree.SubElement(obj, "{" + NS["v"] + "}shape")
            shape.set("style", "width:13pt;height:10pt")
            ole = etree.SubElement(obj, "{" + NS["o"] + "}OLEObject")
            ole.set("ProgID", "Equation.DSMT4")
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as package:
                for item in original.infolist():
                    package.writestr(item, etree.tostring(xml) if item.filename == "word/document.xml" else original.read(item))
                package.writestr("word/embeddings/oleObject1.bin", b"test-only-ole-payload")
        result = reflow_docx_tables(out.getvalue(), plans)
        with zipfile.ZipFile(io.BytesIO(result)) as package:
            rendered = etree.fromstring(package.read("word/document.xml"))
            flow_flag = rendered.find(".//w:tbl/w:tr/w:trPr/w:cantSplit", NS)
            self.assertIsNotNone(flow_flag)
            self.assertEqual(flow_flag.get(qn("w:val")), "0")
            self.assertEqual(package.read("word/embeddings/oleObject1.bin"), b"test-only-ole-payload")
            self.assertEqual(len(rendered.findall(".//w:keepNext", NS)), 0)

    def test_image_caption_pair_in_minipage_enables_keep_next_and_keep_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "figure.png"
            Image.new("RGB", (200, 200), "white").save(path)
            doc = setup_document(Document())
            node = layout(
                [paragraph("Left column text")],
                [image_caption_paragraph("fig1", "Hình 1: Đồ thị hàm số y = f(x)")]
            )
            frozen = copy.deepcopy(node)
            figures = {"fig1": {"storage_path": "/static/images/figure.png"}}
            with patch("doctree.write.docx._resolve_path", return_value=str(path)):
                add_columns(doc, node, figures)
            self.assertEqual(node, frozen)

            parent = doc.tables[0]
            # Outer row maintains cantSplit=0
            parent_flag = parent._tbl.find("w:tr/w:trPr/w:cantSplit", NS)
            self.assertIsNotNone(parent_flag)
            self.assertEqual(parent_flag.get(qn("w:val")), "0")

            # Left column (text only): no keepNext, no keepLines
            left_cell = parent.cell(0, 0)
            self.assertEqual(len(left_cell.paragraphs), 1)
            self.assertFalse(enabled(left_cell.paragraphs[0]._p, "w:pPr/w:keepNext"))
            self.assertFalse(enabled(left_cell.paragraphs[0]._p, "w:pPr/w:keepLines"))

            # Right column (image + caption pair)
            right_cell = parent.cell(0, 1)
            self.assertEqual(len(right_cell.paragraphs), 2)
            p_img, p_caption = right_cell.paragraphs[0], right_cell.paragraphs[1]

            # First paragraph (image) has keepNext enabled, but not keepLines
            self.assertTrue(enabled(p_img._p, "w:pPr/w:keepNext"))
            self.assertFalse(enabled(p_img._p, "w:pPr/w:keepLines"))

            # Second paragraph (caption) has keepLines enabled, but not keepNext
            self.assertTrue(enabled(p_caption._p, "w:pPr/w:keepLines"))
            self.assertFalse(enabled(p_caption._p, "w:pPr/w:keepNext"))
            self.assertEqual("Hình 1: Đồ thị hàm số y = f(x)", p_caption.text)
            # The caption remains a 10pt run after the source relation is rendered.
            self.assertEqual("20", p_caption._p.find(".//w:rPr/w:sz", NS).get(qn("w:val")))

    def test_both_columns_image_caption_pairs_keep_independently(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "figure.png"
            Image.new("RGB", (200, 200), "white").save(path)
            doc = setup_document(Document())
            node = layout(
                [image_caption_paragraph("fig_l", "Hình 1: Đồ thị bên trái")],
                [image_caption_paragraph("fig_r", "Hình 2: Đồ thị bên phải")]
            )
            frozen = copy.deepcopy(node)
            figures = {
                "fig_l": {"storage_path": "/static/images/figure.png"},
                "fig_r": {"storage_path": "/static/images/figure.png"},
            }
            with patch("doctree.write.docx._resolve_path", return_value=str(path)):
                add_columns(doc, node, figures)
            self.assertEqual(node, frozen)

            parent = doc.tables[0]
            parent_flag = parent._tbl.find("w:tr/w:trPr/w:cantSplit", NS)
            self.assertIsNotNone(parent_flag)
            self.assertEqual(parent_flag.get(qn("w:val")), "0")

            for col_idx in (0, 1):
                cell = parent.cell(0, col_idx)
                self.assertEqual(len(cell.paragraphs), 2)
                p_img, p_cap = cell.paragraphs[0], cell.paragraphs[1]
                self.assertTrue(enabled(p_img._p, "w:pPr/w:keepNext"))
                self.assertFalse(enabled(p_img._p, "w:pPr/w:keepLines"))
                self.assertTrue(enabled(p_cap._p, "w:pPr/w:keepLines"))
                self.assertFalse(enabled(p_cap._p, "w:pPr/w:keepNext"))

            self.assertEqual(len(doc.element.findall(".//w:keepNext", NS)), 2)
            self.assertEqual(len(doc.element.findall(".//w:keepLines", NS)), 2)

    def test_single_image_without_caption_does_not_get_keep_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "figure.png"
            Image.new("RGB", (200, 200), "white").save(path)
            doc = setup_document(Document())
            node = layout(
                [paragraph("Left column text")],
                [image_block("fig_solo")]
            )
            figures = {"fig_solo": {"storage_path": "/static/images/figure.png"}}
            with patch("doctree.write.docx._resolve_path", return_value=str(path)):
                add_columns(doc, node, figures)

            parent = doc.tables[0]
            self.assertEqual(len(doc.element.findall(".//w:keepNext", NS)), 0)
            self.assertEqual(len(doc.element.findall(".//w:keepLines", NS)), 0)

    def test_text_only_narrow_paragraphs_do_not_get_keep_flags(self):
        doc = setup_document(Document())
        # C03 pattern: narrow text column with 18 paragraphs + 2 text paragraphs
        left_paragraphs = [paragraph(f"Đoạn văn {i}") for i in range(18)]
        right_paragraphs = [paragraph("Tiêu đề"), paragraph("Nội dung mô tả")]
        node = layout(left_paragraphs, right_paragraphs)
        add_columns(doc, node, {})

        parent = doc.tables[0]
        parent_flag = parent._tbl.find("w:tr/w:trPr/w:cantSplit", NS)
        self.assertIsNotNone(parent_flag)
        self.assertEqual(parent_flag.get(qn("w:val")), "0")

        self.assertEqual(len(doc.element.findall(".//w:keepNext", NS)), 0)
        self.assertEqual(len(doc.element.findall(".//w:keepLines", NS)), 0)

    def test_legacy_non_minipage_columns_with_image_caption_do_not_get_keep_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "figure.png"
            Image.new("RGB", (200, 200), "white").save(path)
            doc = setup_document(Document())
            # Legacy columns: sources=(False, False)
            node = layout(
                [paragraph("Left text")],
                [image_block("fig1"), paragraph("Hình 1: Chú thích")],
                sources=(False, False)
            )
            figures = {"fig1": {"storage_path": "/static/images/figure.png"}}
            with patch("doctree.write.docx._resolve_path", return_value=str(path)):
                add_columns(doc, node, figures)

            self.assertEqual(len(doc.element.findall(".//w:keepNext", NS)), 0)
            self.assertEqual(len(doc.element.findall(".//w:keepLines", NS)), 0)

    def test_nested_data_table_with_caption_does_not_get_keep_flags(self):
        doc = setup_document(Document())
        # C02 pattern: table with caption paragraph
        node = layout(
            [paragraph("Left text")],
            [data_table(), paragraph("Bảng 1: Bảng số liệu thống kê")]
        )
        add_columns(doc, node, {})

        parent = doc.tables[0]
        parent_flag = parent._tbl.find("w:tr/w:trPr/w:cantSplit", NS)
        self.assertIsNotNone(parent_flag)
        self.assertEqual(parent_flag.get(qn("w:val")), "0")

        self.assertEqual(len(doc.element.findall(".//w:keepNext", NS)), 0)
        self.assertEqual(len(doc.element.findall(".//w:keepLines", NS)), 0)
        # Nested table rows must not get cantSplit
        nested_tbl = parent.cell(0, 1).tables[0]._tbl
        self.assertFalse(enabled(nested_tbl, "w:tr/w:trPr/w:cantSplit"))

    def test_image_with_three_paragraphs_does_not_qualify_for_pair_keeping(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "figure.png"
            Image.new("RGB", (200, 200), "white").save(path)
            doc = setup_document(Document())
            # 3 paragraphs: image + 2 caption/text paragraphs
            node = layout(
                [paragraph("Left text")],
                [image_block("fig1"), paragraph("Hình 1: Tiêu đề"), paragraph("Mô tả bổ sung chi tiết")]
            )
            figures = {"fig1": {"storage_path": "/static/images/figure.png"}}
            with patch("doctree.write.docx._resolve_path", return_value=str(path)):
                add_columns(doc, node, figures)

            self.assertEqual(len(doc.element.findall(".//w:keepNext", NS)), 0)
            self.assertEqual(len(doc.element.findall(".//w:keepLines", NS)), 0)

    def test_unrelated_or_malformed_source_relations_never_get_keep_flags(self):
        """Keep scope is tied to one source paragraph, not rendered adjacency."""
        cases = {
            "separate_source_blocks": [image_block("fig1"), paragraph("Independent text")],
            "empty_caption": [{"type": "paragraph", "content": [
                {"type": "image_inline", "figure_id": "fig1"},
                {"type": "hard_break"}, {"type": "text", "text": "  "},
            ]}],
            "math_caption": [{"type": "paragraph", "content": [
                {"type": "image_inline", "figure_id": "fig1"},
                {"type": "hard_break"}, {"type": "math", "tex": r"\text{caption}"},
            ]}],
            "mixed_prose_image_prefix": [{"type": "paragraph", "content": [
                {"type": "text", "text": "Prose before "},
                {"type": "image_inline", "figure_id": "fig1"},
                {"type": "hard_break"}, {"type": "text", "text": "Caption"},
            ]}],
            "extra_hard_break": [{"type": "paragraph", "content": [
                {"type": "image_inline", "figure_id": "fig1"},
                {"type": "hard_break"}, {"type": "hard_break"},
                {"type": "text", "text": "Caption"},
            ]}],
            "extra_image": [{"type": "paragraph", "content": [
                {"type": "image_inline", "figure_id": "fig1"},
                {"type": "image_inline", "figure_id": "fig2"},
                {"type": "hard_break"}, {"type": "text", "text": "Caption"},
            ]}],
            "long_independent_second_paragraph": [image_block("fig1"), paragraph("x " * 200)],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "figure.png"
            Image.new("RGB", (200, 200), "white").save(path)
            figures = {
                "fig1": {"storage_path": "/static/images/figure.png"},
                "fig2": {"storage_path": "/static/images/figure.png"},
            }
            for name, blocks in cases.items():
                with self.subTest(name=name):
                    doc = setup_document(Document())
                    node = layout([paragraph("Left")], blocks)
                    with patch("doctree.write.docx._resolve_path", return_value=str(path)):
                        add_columns(doc, node, figures)
                    self.assertEqual(len(doc.element.findall(".//w:keepNext", NS)), 0)
                    self.assertEqual(len(doc.element.findall(".//w:keepLines", NS)), 0)

    def test_caption_before_image_inverted_order_does_not_qualify(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "figure.png"
            Image.new("RGB", (200, 200), "white").save(path)
            doc = setup_document(Document())
            # Inverted order: caption first, image second
            node = layout(
                [paragraph("Left text")],
                [paragraph("Hình 1: Chú thích đặt trước"), image_block("fig1")]
            )
            figures = {"fig1": {"storage_path": "/static/images/figure.png"}}
            with patch("doctree.write.docx._resolve_path", return_value=str(path)):
                add_columns(doc, node, figures)

            self.assertEqual(len(doc.element.findall(".//w:keepNext", NS)), 0)
            self.assertEqual(len(doc.element.findall(".//w:keepLines", NS)), 0)

    def test_two_images_in_column_does_not_qualify(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "figure.png"
            Image.new("RGB", (200, 200), "white").save(path)
            doc = setup_document(Document())
            # 2 images, no caption text
            node = layout(
                [paragraph("Left text")],
                [image_block("fig1"), image_block("fig2")]
            )
            figures = {
                "fig1": {"storage_path": "/static/images/figure.png"},
                "fig2": {"storage_path": "/static/images/figure.png"},
            }
            with patch("doctree.write.docx._resolve_path", return_value=str(path)):
                add_columns(doc, node, figures)

            self.assertEqual(len(doc.element.findall(".//w:keepNext", NS)), 0)
            self.assertEqual(len(doc.element.findall(".//w:keepLines", NS)), 0)


if __name__ == "__main__":
    unittest.main()
