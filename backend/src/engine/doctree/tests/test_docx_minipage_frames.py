"""5D4B source-to-OOXML mapping contract; no native Word/MathType calls."""
from __future__ import annotations

from copy import deepcopy
import io
import zipfile
import unittest
from unittest.mock import patch

from docx import Document
from lxml import etree

from doctree.read.tex_presentation import UnsupportedPresentation
from doctree.write.docx import add_blocks
from doctree.write.docx_minipage_frames import (
    COLUMN_PREFIX, PREFIX, build_candidate, validate_frame_mapping,
)
from doctree.write.docx_preflight_contract import (
    PreflightContractError, collect_frame_manifest, freeze_artifact,
)


def minipage(text, height="6cm", *, inner="t", outer="c"):
    column = {
        "width": 0.5,
        "align": "left",
        "valign": {"t": "top", "c": "center", "b": "bottom"}[outer],
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}],
    }
    column["minipage"] = {"width": r".5\linewidth", "position": outer,
                          "height": height, "inner_position": inner}
    return column


def columns(*items):
    return {"type": "columns", "columns": list(items)}


def tree(*items):
    return {"type": "doc", "content": list(items)}


def source_set():
    nested = {"type": "table", "rows": [[{"content": [columns(minipage("nested"))]}]]}
    listed = {"type": "list", "ordered": False,
              "items": [[columns(minipage("listed"))]]}
    # Three distinct frame positions, including nested block containers.
    return [tree(columns(minipage("left"), minipage("right"))),
            tree(nested), tree(listed)]


def nested_frame_source():
    nested_frame = columns(minipage("inner table frame"))
    inner_table = {"type": "table", "rows": [[{"content": [nested_frame]}]]}
    outer = minipage("outer frame")
    outer["content"] = [inner_table]
    return [tree(columns(outer, minipage("right sibling frame")))]


def serialize_document(document, batch, equation_format="omml"):
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


class DocxMinipageFrameMappingTests(unittest.TestCase):
    def make_candidate(self, sources=None, *, embed=None):
        sources = deepcopy(source_set() if sources is None else sources)
        with patch("doctree.write.docx_minipage_frames.finalize_math_document",
                   side_effect=serialize_document), \
             patch("doctree.write.docx_minipage_frames.embed_document_fonts",
                   side_effect=embed or (lambda data: data)):
            artifact = build_candidate(sources, figures={})
        return artifact, sources

    def assert_mapping_rejected(self, changed_root, artifact):
        payload = replace_document_xml(
            artifact.docx_bytes,
            etree.tostring(changed_root, xml_declaration=True, encoding="UTF-8", standalone=True),
        )
        with self.assertRaises((PreflightContractError, UnsupportedPresentation)):
            validate_frame_mapping(payload, artifact.manifest)

    def test_nested_and_repeated_tree_sources_map_bijectively_and_deterministically(self):
        artifact1, sources = self.make_candidate()
        artifact2, _ = self.make_candidate()
        manifest = artifact1.manifest
        self.assertEqual(len(manifest.frames), 4)
        self.assertEqual(len({frame.frame_id for frame in manifest.frames}), 4)
        self.assertEqual(manifest, artifact2.manifest)
        self.assertEqual(sources, source_set())
        validate_frame_mapping(artifact1.docx_bytes, manifest)
        with zipfile.ZipFile(io.BytesIO(artifact1.docx_bytes)) as package:
            root = etree.fromstring(package.read("word/document.xml"))
        captions = root.xpath("//*[local-name()='tblCaption']/@*[local-name()='val']")
        frame_captions = [caption for caption in captions if caption.startswith(PREFIX)]
        column_groups = [caption for caption in captions if caption.startswith(COLUMN_PREFIX)]
        self.assertEqual(len(frame_captions), 4)
        self.assertEqual(len(set(frame_captions)), 4)
        self.assertEqual(len(column_groups), 3)
        self.assertEqual(len(set(column_groups)), 3)

        shared = tree(columns(minipage("same Python object")))
        aliased = [shared, shared]
        aliased_artifact, _ = self.make_candidate(aliased)
        self.assertEqual(len(aliased_artifact.manifest.frames), 2)
        self.assertNotEqual(aliased_artifact.manifest.frames[0].frame_id,
                            aliased_artifact.manifest.frames[1].frame_id)
        validate_frame_mapping(aliased_artifact.docx_bytes, aliased_artifact.manifest)

        # A height frame can contain a distinct nested height frame. OOXML order
        # is parent -> descendants -> next sibling, matching the source walk.
        nested_artifact, _ = self.make_candidate(nested_frame_source())
        self.assertEqual(len(nested_artifact.manifest.frames), 3)
        validate_frame_mapping(nested_artifact.docx_bytes, nested_artifact.manifest)

    def test_default_writer_uses_flexible_height_without_qa_markers(self):
        source = tree(columns(minipage("guard")))
        document = Document()
        add_blocks(document, source["content"], figures={})
        self.assertEqual(len(document.tables), 1)
        self.assertIn("guard", document.tables[0].cell(0, 0).text)
        self.assertEqual(document.tables[0].cell(0, 0).vertical_alignment, 0)  # inner t
        self.assertIsNone(document.tables[0].rows[0].height)
        self.assertFalse(document.element.xpath(".//w:tblCaption"))
        self.assertFalse(document.element.xpath(".//w:tblDescription"))

        forged = self.make_candidate([tree(columns(minipage("hidden")))])[0].docx_bytes
        clean = remove_frame_markers(forged)
        with self.assertRaises(PreflightContractError):
            freeze_artifact(clean, collect_frame_manifest([]))

    def test_context_scope_resets_after_writer_converter_and_font_failures(self):
        valid = source_set()[:1]
        bad_group = tree(columns(minipage("height", inner="b")))
        with self.assertRaises(UnsupportedPresentation):
            self.make_candidate([bad_group])
        # Inner bottom alignment belongs to the ordinary flexible Word path;
        # only the experimental fixed-height QA frame profile rejects it.
        ordinary = Document()
        add_blocks(ordinary, bad_group["content"], figures={})
        self.assertEqual(ordinary.tables[0].cell(0, 0).vertical_alignment, 3)  # bottom

        with patch("doctree.write.docx_minipage_frames.finalize_math_document",
                   side_effect=RuntimeError("mock finalize failure")), \
             patch("doctree.write.docx_minipage_frames.embed_document_fonts", side_effect=lambda data: data):
            with self.assertRaises(RuntimeError):
                build_candidate(valid, figures={})
        after_converter_failure = Document()
        add_blocks(after_converter_failure, valid[0]["content"], figures={})
        self.assertEqual(len(after_converter_failure.tables), 1)

        with patch("doctree.write.docx_minipage_frames.finalize_math_document",
                   side_effect=serialize_document), \
             patch("doctree.write.docx_minipage_frames.embed_document_fonts",
                   side_effect=RuntimeError("mock font failure")):
            with self.assertRaises(RuntimeError):
                build_candidate(valid, figures={})
        after_font_failure = Document()
        add_blocks(after_font_failure, valid[0]["content"], figures={})
        self.assertEqual(len(after_font_failure.tables), 1)

    def test_mapping_rejects_missing_duplicate_foreign_reordered_and_empty_manifest_markers(self):
        artifact, _ = self.make_candidate()
        document_xml_name = "word/document.xml"
        with zipfile.ZipFile(io.BytesIO(artifact.docx_bytes)) as package:
            original_xml = package.read(document_xml_name)
        root = etree.fromstring(original_xml)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        captions = root.xpath("//w:tblCaption", namespaces=ns)
        self.assertGreaterEqual(len(captions), 4)

        def assert_rejected(changed_root, manifest=artifact.manifest):
            payload = replace_document_xml(artifact.docx_bytes,
                                           etree.tostring(changed_root, xml_declaration=True,
                                                          encoding="UTF-8", standalone=True))
            with self.assertRaises((PreflightContractError, UnsupportedPresentation)):
                validate_frame_mapping(payload, manifest)

        missing = deepcopy(root)
        missing.xpath("//w:tblCaption", namespaces=ns)[0].getparent().remove(
            missing.xpath("//w:tblCaption", namespaces=ns)[0])
        assert_rejected(missing)

        duplicate = deepcopy(root)
        nodes = duplicate.xpath("//w:tblCaption", namespaces=ns)
        nodes[1].set(nodes[1].keys()[0], nodes[0].get(nodes[0].keys()[0]))
        assert_rejected(duplicate)

        foreign = deepcopy(root)
        nodes = foreign.xpath("//w:tblCaption", namespaces=ns)
        nodes[0].set(nodes[0].keys()[0], PREFIX + "efmp_foreign")
        assert_rejected(foreign)

        reordered = deepcopy(root)
        nodes = reordered.xpath("//w:tblCaption", namespaces=ns)
        attr = nodes[0].keys()[0]
        nodes[0].set(attr, nodes[1].get(attr))
        nodes[1].set(attr, captions[0].get(attr))
        assert_rejected(reordered)

        empty = collect_frame_manifest([])
        assert_rejected(deepcopy(root), empty)

    def test_mapping_rejects_altered_dimensions_alignment_and_wrong_location(self):
        artifact, _ = self.make_candidate()
        with zipfile.ZipFile(io.BytesIO(artifact.docx_bytes)) as package:
            xml = package.read("word/document.xml")
        root = etree.fromstring(xml)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        frames = root.xpath("//w:tbl[w:tblPr/w:tblCaption[starts-with(@w:val, $prefix)]]",
                            namespaces=ns, prefix=PREFIX)
        self.assertEqual(len(frames), 4)

        bad_height = deepcopy(root)
        bad_frame = bad_height.xpath("//w:tbl[w:tblPr/w:tblCaption[starts-with(@w:val, $prefix)]]",
                                     namespaces=ns, prefix=PREFIX)[0]
        height = bad_frame.xpath("./w:tr/w:trPr/w:trHeight", namespaces=ns)[0]
        height.set("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val",
                   str(int(height.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val")) + 1))
        self.assert_mapping_rejected(bad_height, artifact)

        bad_alignment = deepcopy(root)
        bad_frame = bad_alignment.xpath("//w:tbl[w:tblPr/w:tblCaption[starts-with(@w:val, $prefix)]]",
                                        namespaces=ns, prefix=PREFIX)[0]
        valign = bad_frame.xpath(".//w:tcPr/w:vAlign", namespaces=ns)[0]
        valign.set("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val", "bottom")
        self.assert_mapping_rejected(bad_alignment, artifact)

        wrong_parent = deepcopy(root)
        nodes = wrong_parent.xpath("//w:tbl[w:tblPr/w:tblCaption[starts-with(@w:val, $prefix)]]",
                                   namespaces=ns, prefix=PREFIX)
        nodes[0].addnext(nodes[1])
        self.assert_mapping_rejected(wrong_parent, artifact)

        # The outer columns wrapper must keep natural height and its physical
        # one-row/one-cell-per-column topology. A valid frame row nested inside
        # it must not make malformed wrapper geometry acceptable.
        group_xpath = "//w:tbl[w:tblPr/w:tblCaption[starts-with(@w:val, $prefix)]]"
        groups = root.xpath(group_xpath, namespaces=ns, prefix=COLUMN_PREFIX)
        self.assertEqual(len(groups), 3)

        group_with_height = deepcopy(root)
        group = group_with_height.xpath(group_xpath, namespaces=ns, prefix=COLUMN_PREFIX)[0]
        row_props = group.xpath("./w:tr/w:trPr", namespaces=ns)[0]
        etree.SubElement(row_props, "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}trHeight",
                         {"{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val": "1",
                          "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}hRule": "exact"})
        self.assert_mapping_rejected(group_with_height, artifact)

        group_without_cant_split = deepcopy(root)
        group = group_without_cant_split.xpath(group_xpath, namespaces=ns, prefix=COLUMN_PREFIX)[0]
        group.xpath("./w:tr/w:trPr/w:cantSplit", namespaces=ns)[0].getparent().remove(
            group.xpath("./w:tr/w:trPr/w:cantSplit", namespaces=ns)[0])
        self.assert_mapping_rejected(group_without_cant_split, artifact)

        group_cant_split_off = deepcopy(root)
        group = group_cant_split_off.xpath(group_xpath, namespaces=ns, prefix=COLUMN_PREFIX)[0]
        group.xpath("./w:tr/w:trPr/w:cantSplit", namespaces=ns)[0].set(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val", "0")
        self.assert_mapping_rejected(group_cant_split_off, artifact)

        # Merges can disguise the actual source cell count or change which
        # physical cell contains a frame, so reject them on both wrapper and
        # frame cells.
        for merge_tag in ("gridSpan", "vMerge"):
            group_merge = deepcopy(root)
            group = group_merge.xpath(group_xpath, namespaces=ns, prefix=COLUMN_PREFIX)[0]
            cell_props = group.xpath("./w:tr/w:tc[1]/w:tcPr", namespaces=ns)[0]
            etree.SubElement(cell_props,
                             f"{{http://schemas.openxmlformats.org/wordprocessingml/2006/main}}{merge_tag}")
            self.assert_mapping_rejected(group_merge, artifact)

            frame_merge = deepcopy(root)
            frame = frame_merge.xpath("//w:tbl[w:tblPr/w:tblCaption[starts-with(@w:val, $prefix)]]",
                                      namespaces=ns, prefix=PREFIX)[0]
            cell_props = frame.xpath("./w:tr/w:tc/w:tcPr", namespaces=ns)[0]
            etree.SubElement(cell_props,
                             f"{{http://schemas.openxmlformats.org/wordprocessingml/2006/main}}{merge_tag}")
            self.assert_mapping_rejected(frame_merge, artifact)

    def test_candidate_freezes_only_after_math_then_font_embedding_and_mapping_survives(self):
        events = []
        source = source_set()[:1]

        def finalize(document, batch, equation_format="omml"):
            events.append("math-finalize-and-table-reflow")
            return serialize_document(document, batch, equation_format)

        def embed(data):
            events.append("font-embed")
            validate_frame_mapping(data, collect_frame_manifest(source), require_finalized=False)
            return data

        with patch("doctree.write.docx_minipage_frames.finalize_math_document",
                   side_effect=finalize), \
             patch("doctree.write.docx_minipage_frames.embed_document_fonts", side_effect=embed):
            artifact = build_candidate(source, figures={})
        events.append("frozen-artifact-returned")
        self.assertEqual(events, ["math-finalize-and-table-reflow", "font-embed", "frozen-artifact-returned"])
        validate_frame_mapping(artifact.docx_bytes, artifact.manifest)
        self.assertEqual(len(artifact.manifest.frames), 2)

    def test_converter_or_font_step_cannot_drop_or_rewrite_mapping(self):
        source = source_set()[:1]

        def strip_mapping(document, batch, equation_format="omml"):
            payload = serialize_document(document, batch, equation_format)
            return remove_frame_markers(payload)

        with patch("doctree.write.docx_minipage_frames.finalize_math_document",
                   side_effect=strip_mapping), \
             patch("doctree.write.docx_minipage_frames.embed_document_fonts", side_effect=lambda data: data):
            with self.assertRaises((PreflightContractError, UnsupportedPresentation)):
                build_candidate(source, figures={})

        def alter_after_embedding(data):
            with zipfile.ZipFile(io.BytesIO(data)) as package:
                xml = package.read("word/document.xml")
            changed = xml.replace(b"efmp_", b"foreign_", 1)
            return replace_document_xml(data, changed)

        with patch("doctree.write.docx_minipage_frames.finalize_math_document",
                   side_effect=serialize_document), \
             patch("doctree.write.docx_minipage_frames.embed_document_fonts",
                   side_effect=alter_after_embedding):
            with self.assertRaises((PreflightContractError, UnsupportedPresentation)):
                build_candidate(source, figures={})

    def test_final_package_preserves_math_and_media_parts_through_font_stage(self):
        source = source_set()[:1]
        payloads = {
            "word/embeddings/oleObject1.bin": b"MTEF-sentinel-payload",
            "word/media/image_eq1.wmf": b"WMF-sentinel-preview",
        }

        def finalize_with_sentinels(document, batch, equation_format="omml"):
            data = serialize_document(document, batch, equation_format)
            output = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(data)) as original, zipfile.ZipFile(output, "w") as target:
                for info in original.infolist():
                    target.writestr(info, original.read(info.filename))
                for name, value in payloads.items():
                    target.writestr(name, value)
            return output.getvalue()

        def embed_and_check(data):
            with zipfile.ZipFile(io.BytesIO(data)) as package:
                self.assertEqual({name: package.read(name) for name in payloads}, payloads)
            return data

        with patch("doctree.write.docx_minipage_frames.finalize_math_document",
                   side_effect=finalize_with_sentinels), \
             patch("doctree.write.docx_minipage_frames.embed_document_fonts",
                   side_effect=embed_and_check):
            artifact = build_candidate(source, figures={})
        with zipfile.ZipFile(io.BytesIO(artifact.docx_bytes)) as package:
            self.assertEqual({name: package.read(name) for name in payloads}, payloads)


def replace_document_xml(data, replacement):
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(output, "w") as target:
        for info in source.infolist():
            target.writestr(info, replacement if info.filename == "word/document.xml" else source.read(info.filename))
    return output.getvalue()


def remove_frame_markers(data):
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        root = etree.fromstring(package.read("word/document.xml"))
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    markers = root.xpath(
        "//w:tblCaption[starts-with(@w:val, $prefix)] | "
        "//w:tblDescription[contains(@w:val, 'manifest_sha256')]",
        namespaces=ns, prefix=PREFIX,
    )
    for marker in markers:
        marker.getparent().remove(marker)
    xml = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    return replace_document_xml(data, xml)


if __name__ == "__main__":
    unittest.main()
