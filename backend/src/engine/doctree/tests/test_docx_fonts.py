"""Portable, synthetic regressions for DOCX font collection and embedding.

Tests inspect OOXML and embedded font bytes only. No Office/MathType/COM/worker
process is launched and no host font is installed.
"""
from __future__ import annotations

import hashlib
import io
import logging
import posixpath
import tempfile
import unittest
import uuid
import zipfile
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from lxml import etree as ET

from doctree.write.docx_font_usage import collect_used_fonts


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
V = "urn:schemas-microsoft-com:vml"
O = "urn:schemas-microsoft-com:office:office"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
NS = {"w": W, "r": R, "m": M, "a": A, "v": V, "o": O,
      "rel": REL, "ct": CT}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _package_parts(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        if len(names) != len(set(names)):
            raise AssertionError("fixture has duplicate ZIP members")
        return {name: zf.read(name) for name in names}


def _package_bytes(parts: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in parts.items():
            zf.writestr(name, data)
    return out.getvalue()


def _xml(data: bytes):
    return ET.fromstring(data, ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))


def _make_font(path: Path, family: str, *, bold=False, italic=False, fs_type=0) -> bytes:
    """Write a tiny valid TTF whose OS/2/name metadata can be independently read."""
    style = "Bold Italic" if bold and italic else "Bold" if bold else "Italic" if italic else "Regular"
    ps_family = "".join(c for c in family if c.isalnum())
    ps_style = style.replace(" ", "")
    fb = FontBuilder(1000, isTTF=True)
    order = [".notdef", "space", "A"]
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap({0x20: "space", 0x41: "A"})
    glyphs = {}
    for name in order:
        pen = TTGlyphPen(None)
        if name == "A":
            pen.moveTo((100, 0)); pen.lineTo((300, 700)); pen.lineTo((500, 0)); pen.closePath()
        glyphs[name] = pen.glyph()
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics({".notdef": (600, 0), "space": (300, 0), "A": (600, 0)})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({
        "familyName": family, "styleName": style,
        "uniqueFontIdentifier": f"{family} {style} TestFixture",
        "fullName": f"{family} {style}", "psName": f"{ps_family}-{ps_style}",
        "typographicFamily": family, "typographicSubfamily": style,
    })
    fb.setupOS2(
        sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200,
        usWeightClass=700 if bold else 400, fsType=fs_type,
        fsSelection=(0x20 if bold else 0) | (0x01 if italic else 0),
    )
    fb.setupPost()
    fb.setupMaxp()
    fb.setupHead(macStyle=(1 if bold else 0) | (2 if italic else 0), created=3_700_000_000, modified=3_700_000_000)
    fb.save(path)
    raw = path.read_bytes()
    # Verify the fixture itself is a readable TTF with the intended installable metadata.
    with TTFont(io.BytesIO(raw)) as font:
        assert font["OS/2"].fsType == fs_type
        assert font["OS/2"].usWeightClass == (700 if bold else 400)
    return raw


def _build_usage_fixture() -> bytes:
    doc = Document()
    styles = doc.styles

    # docDefaults is the source for the plain run with no direct/style font.
    style_root = styles.element
    defaults = style_root.find(qn("w:docDefaults"))
    if defaults is None:
        defaults = OxmlElement("w:docDefaults")
        style_root.insert(0, defaults)
    rpr_default = defaults.find(qn("w:rPrDefault"))
    if rpr_default is None:
        rpr_default = OxmlElement("w:rPrDefault"); defaults.append(rpr_default)
    default_rpr = rpr_default.find(qn("w:rPr"))
    if default_rpr is None:
        default_rpr = OxmlElement("w:rPr"); rpr_default.append(default_rpr)
    default_fonts = default_rpr.find(qn("w:rFonts"))
    if default_fonts is None:
        default_fonts = OxmlElement("w:rFonts")
        default_rpr.append(default_fonts)
    for attr in list(default_fonts.attrib):
        if attr.rsplit("}", 1)[-1].lower().endswith("theme"):
            del default_fonts.attrib[attr]
    default_fonts.set(qn("w:ascii"), "DefaultFace")
    default_fonts.set(qn("w:hAnsi"), "DefaultFace")

    # An inherited character style contributes the face and italic property.
    base_style = styles.add_style("InheritedBase", WD_STYLE_TYPE.CHARACTER)
    base_style.font.name = "InheritedFace"
    base_style.font.italic = True
    child_style = styles.add_style("InheritedChild", WD_STYLE_TYPE.CHARACTER)
    child_style.base_style = base_style
    unused_style = styles.add_style("UnusedFontStyle", WD_STYLE_TYPE.CHARACTER)
    unused_style.font.name = "UnusedFace"

    # A run that uses a theme slot must resolve against the package's major Latin face.
    theme_run = doc.add_paragraph().add_run("Theme")
    theme_rpr = theme_run._r.get_or_add_rPr()
    theme_fonts = theme_rpr.rFonts
    if theme_fonts is None:
        theme_fonts = OxmlElement("w:rFonts")
        theme_rpr.append(theme_fonts)
    theme_fonts.set(qn("w:asciiTheme"), "majorHAnsi")
    theme_fonts.set(qn("w:hAnsiTheme"), "majorHAnsi")

    paragraph = doc.add_paragraph()
    paragraph.add_run("docDefaults ")
    inherited = paragraph.add_run("inherited")
    inherited.style = child_style
    paragraph.add_run(" ")
    for bold, italic in ((False, False), (True, False), (False, True), (True, True)):
        run = paragraph.add_run("style")
        run.font.name = "FourStyle"
        run.bold, run.italic = bold, italic

    header_run = doc.sections[0].header.paragraphs[0].add_run("Header")
    header_run.font.name = "HeaderFace"
    footer_run = doc.sections[0].footer.paragraphs[0].add_run("Footer")
    footer_run.font.name = "FooterFace"
    cell_run = doc.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0].add_run("Table")
    cell_run.font.name = "TableFace"

    # Add fake Math/OLE/DrawingML references. They are metadata/cache content,
    # not visible Word text runs whose fonts belong in the embedded font set.
    body = doc._element.body
    p = body.find(qn("w:p"))
    math = ET.SubElement(p, "{%s}oMath" % M)
    math_run = ET.SubElement(math, "{%s}r" % M)
    math_rpr = ET.SubElement(math_run, "{%s}rPr" % M)
    math_font = ET.SubElement(math_rpr, "{%s}rFonts" % W)
    math_font.set("{%s}ascii" % W, "MathOnlyFace")
    ET.SubElement(math_run, "{%s}t" % M).text = "Math"
    obj = ET.SubElement(p, "{%s}object" % W)
    ole = ET.SubElement(obj, "{%s}OLEObject" % O)
    ole.set("ProgID", "Equation.DSMT4")
    ole.set("ObjectID", "_test_font_only_ole")
    drawing = ET.SubElement(p, "{%s}drawing" % W)
    docpr = ET.SubElement(drawing, "{%s}docPr" % NS["wp"] if "wp" in NS else "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr")
    docpr.set("descr", "MediaOnlyFace")

    out = io.BytesIO(); doc.save(out)
    parts = _package_parts(out.getvalue())

    # Set the major Latin theme font deterministically.
    theme_name = next(n for n in parts if n.startswith("word/theme/") and n.endswith(".xml"))
    theme_root = _xml(parts[theme_name])
    major = theme_root.find(".//{%s}majorFont/{%s}latin" % (A, A))
    major.set("typeface", "ThemeMajorFace")
    parts[theme_name] = ET.tostring(theme_root, xml_declaration=True, encoding="UTF-8", standalone=True)
    parts["word/media/sentinel.wmf"] = b"media text font must not be scanned: MediaOnlyFace"
    parts["word/embeddings/sentinel.bin"] = b"OLE metadata font must not be scanned: OleOnlyFace"
    return _package_bytes(parts)


def _make_logger(stream):
    logger = logging.getLogger(f"docx-font-test-{id(stream)}")
    logger.handlers.clear(); logger.propagate = False; logger.setLevel(logging.DEBUG)
    handler = logging.StreamHandler(stream); handler.setLevel(logging.DEBUG); logger.addHandler(handler)
    return logger


class DocxFontUsageTests(unittest.TestCase):
    def test_resolves_visible_runs_across_word_parts_and_excludes_math_ole_and_media(self):
        from doctree.write.docx_font_usage import collect_used_fonts

        parts = _package_parts(_build_usage_fixture())
        used = collect_used_fonts(parts)
        expected = {
            ("DefaultFace", False, False),
            ("InheritedFace", False, True),
            ("FourStyle", False, False), ("FourStyle", True, False),
            ("FourStyle", False, True), ("FourStyle", True, True),
            ("ThemeMajorFace", False, False),
            ("HeaderFace", False, False), ("FooterFace", False, False),
            ("TableFace", False, False),
        }
        self.assertEqual(used, expected)
        self.assertFalse(any("OnlyFace" in family or family == "UnusedFace" for family, _, _ in used))


class DocxFontEmbeddingTests(unittest.TestCase):
    def _font_dir(self, root: Path):
        family_styles = {
            "DefaultFace": [(False, False)],
            "FourStyle": [(False, False), (True, False), (False, True), (True, True)],
            "InheritedFace": [(False, True)],
            "ThemeMajorFace": [(False, False)],
            "HeaderFace": [(False, False)],
            "FooterFace": [(False, False)],
            "TableFace": [(False, False)],
        }
        originals = {}
        for family, styles in family_styles.items():
            for bold, italic in styles:
                name = f"{family}-{int(bold)}-{int(italic)}.ttf"
                path = root / name
                originals[(family, bold, italic)] = _make_font(path, family, bold=bold, italic=italic)
        return originals

    def test_embeds_all_used_style_slots_roundtrips_bytes_and_is_idempotent(self):
        from doctree.write.docx_fonts import embed_document_fonts

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original_fonts = self._font_dir(root)
            source = _build_usage_fixture()
            source_parts = _package_parts(source)
            source_parts["word/embeddings/sentinel.bin"] = b"OLE payload exact preservation sentinel"
            source_parts["word/media/sentinel.wmf"] = b"WMF preview exact preservation sentinel"
            source = _package_bytes(source_parts)
            embedded = embed_document_fonts(source, font_directories=[root])
            parts = _package_parts(embedded)

            # The package contains the complete four-style family and each visible
            # single-style family; no unreferenced/Math/OLE/media family is embedded.
            font_table = _xml(parts["word/fontTable.xml"])
            fonts = {node.get("{%s}name" % W): node for node in font_table.xpath("//w:font", namespaces=NS)}
            self.assertTrue({family for family, _, _ in original_fonts}.issubset(fonts))
            self.assertFalse({"UnusedFace", "MathOnlyFace", "OleOnlyFace", "MediaOnlyFace"} & set(fonts))
            rel_root = _xml(parts["word/_rels/fontTable.xml.rels"])
            rels = {node.get("Id"): node for node in rel_root}
            settings = _xml(parts["word/settings.xml"])
            self.assertTrue(settings.xpath("//w:embedTrueTypeFonts", namespaces=NS))

            expected_slots = {
                "FourStyle": {"embedRegular", "embedBold", "embedItalic", "embedBoldItalic"},
                "DefaultFace": {"embedRegular"}, "InheritedFace": {"embedItalic"},
                "ThemeMajorFace": {"embedRegular"}, "HeaderFace": {"embedRegular"},
                "FooterFace": {"embedRegular"}, "TableFace": {"embedRegular"},
            }
            embedded_count = 0
            for family, slots in expected_slots.items():
                font_node = fonts[family]
                actual_slots = {ET.QName(child).localname for child in font_node if ET.QName(child).localname.startswith("embed")}
                self.assertEqual(actual_slots, slots, family)
                for slot in slots:
                    child = font_node.find("{%s}%s" % (W, slot))
                    rid = child.get("{%s}id" % R)
                    key_text = child.get("{%s}fontKey" % W)
                    self.assertIsNotNone(key_text)
                    rel = rels[rid]
                    self.assertTrue(rel.get("Type", "").endswith("/font"))
                    target = posixpath.normpath(posixpath.join("word", rel.get("Target")))
                    obfuscated = parts[target]
                    self.assertTrue(target.lower().endswith(".odttf"))
                    key = uuid.UUID(key_text.strip("{}" )).bytes[::-1]
                    restored = bytearray(obfuscated)
                    for i in range(min(32, len(restored))):
                        restored[i] ^= key[i % 16]
                    style = (slot == "embedBold" or slot == "embedBoldItalic", slot == "embedItalic" or slot == "embedBoldItalic")
                    expected = original_fonts[(family, *style)]
                    self.assertEqual(bytes(restored), expected, f"obfuscated TTF roundtrip {family}/{slot}")
                    with TTFont(io.BytesIO(restored)) as parsed:
                        self.assertEqual(parsed["OS/2"].fsType, 0)
                    embedded_count += 1
            self.assertEqual(embedded_count, 10)
            self.assertEqual(parts["word/embeddings/sentinel.bin"], source_parts["word/embeddings/sentinel.bin"])
            self.assertEqual(parts["word/media/sentinel.wmf"], source_parts["word/media/sentinel.wmf"])

            # Repeating the operation must not add duplicate fonts or alter OOXML payloads.
            again = _package_parts(embed_document_fonts(embedded, font_directories=[root]))
            self.assertEqual(again, parts)

    def test_restricted_reserved_missing_fonts_skip_safely_and_allowed_font_still_embeds(self):
        from doctree.write.docx_fonts import embed_document_fonts

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            allowed = _make_font(root / "AllowedFace.ttf", "AllowedFace")
            no_subset = _make_font(root / "NoSubsetFace.ttf", "NoSubsetFace", fs_type=0x0100)
            _make_font(root / "RestrictedFace.ttf", "RestrictedFace", fs_type=0x0002)
            _make_font(root / "ReservedFace.ttf", "ReservedFace", fs_type=0x0001)
            _make_font(root / "BitmapFace.ttf", "BitmapFace", fs_type=0x0200)
            doc = Document()
            for family in ("AllowedFace", "NoSubsetFace", "RestrictedFace", "ReservedFace", "BitmapFace", "MissingFace"):
                run = doc.add_paragraph().add_run(family)
                run.font.name = family
            stream = io.BytesIO(); doc.save(stream)
            log_stream = io.StringIO(); logger = _make_logger(log_stream)
            output = embed_document_fonts(stream.getvalue(), logger=logger, font_directories=[root])
            parts = _package_parts(output)
            table = _xml(parts["word/fontTable.xml"])
            embedded_families = {n.get("{%s}name" % W) for n in table.xpath("//w:font[*[starts-with(local-name(),'embed')]]", namespaces=NS)}
            self.assertEqual(embedded_families, {"AllowedFace", "NoSubsetFace"})
            for name in ("RestrictedFace", "ReservedFace", "BitmapFace", "MissingFace"):
                self.assertIn(name, log_stream.getvalue())
            self.assertNotIn("NoSubsetFace", log_stream.getvalue())
            self.assertEqual(parts["word/document.xml"], _package_parts(stream.getvalue())["word/document.xml"])
            self.assertEqual(allowed[:4], b"\x00\x01\x00\x00")
            self.assertEqual(no_subset[:4], b"\x00\x01\x00\x00")

    def test_malformed_and_conflicting_packages_fail_closed_without_corrupting_input(self):
        from doctree.write.docx_fonts import embed_document_fonts

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); self._font_dir(root)
            logger = _make_logger(io.StringIO())
            malformed = b"not a DOCX zip"
            self.assertEqual(embed_document_fonts(malformed, logger=logger, font_directories=[root]), malformed)

            source = _build_usage_fixture()
            parts = _package_parts(source)
            parts["word/fontTable.xml"] = (
                b"<w:fonts xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main' "
                b"xmlns:r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'>"
                b"<w:font w:name='BrokenExisting'><w:embedRegular r:id='rIdMissing' "
                b"w:fontKey='{00112233-4455-6677-8899-AABBCCDDEEFF}'/></w:font></w:fonts>"
            )
            conflicted = _package_bytes(parts)
            self.assertEqual(embed_document_fonts(conflicted, logger=logger, font_directories=[root]), conflicted)


class DocxFontExportIntegrationTests(unittest.TestCase):
    def test_default_export_paths_embed_fonts_after_mocked_math_finalization(self):
        from doctree.write import docx as doctree_docx
        from doctree.write import docx_math
        from doctree.write import docx_fonts
        from exporters import docx_exporter

        events = []
        def embed(data, **kwargs):
            events.append(("embed", data[:2]))
            return data
        def flush(doc, batch, **kwargs):
            events.append(("math_flush", len(batch)))
        def finalize(doc, batch, equation_format="omml", **kwargs):
            events.append(("math_finalize", equation_format))
            stream = io.BytesIO(); doc.save(stream); return stream.getvalue()

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "to_docx.docx"
            with patch.object(docx_fonts, "embed_document_fonts", side_effect=embed), \
                 patch.object(docx_math, "flush_math_batch", side_effect=flush):
                result = doctree_docx.to_docx([], path)
            self.assertEqual(result, path)
            self.assertTrue(path.is_file())
            self.assertEqual([event[0] for event in events], ["math_flush", "embed"])
            self.assertEqual(_package_parts(path.read_bytes())["[Content_Types].xml"][:1], b"<")

            events.clear()
            path2 = Path(temp) / "render_exam.docx"
            with patch.object(docx_fonts, "embed_document_fonts", side_effect=embed), \
                 patch.object(docx_math, "finalize_math_document", side_effect=finalize):
                result2 = docx_exporter.render_exam_docx([], path2)
            self.assertEqual(result2, path2)
            self.assertEqual([event[0] for event in events], ["math_finalize", "embed"])
            self.assertEqual(events[0], ("math_finalize", "omml"))
            with zipfile.ZipFile(path2) as zf:
                self.assertIsNone(zf.testzip())


if __name__ == "__main__":
    unittest.main()
