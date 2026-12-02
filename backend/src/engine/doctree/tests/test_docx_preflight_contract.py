"""Contract tests for the disconnected, fail closed Word preflight interface."""
from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
import io
import zipfile
import unittest
from unittest.mock import patch

from docx import Document

from doctree.read.tex_presentation import UnsupportedPresentation
from doctree.write.docx_preflight_contract import (
    FrameDecision,
    PreflightContractError,
    ProviderReport,
    collect_frame_manifest,
    freeze_artifact,
    release_artifact,
)
from doctree.write.docx import add_blocks
from doctree.write.docx_minipage_frames import build_candidate


def minipage(text, *, height="6cm", inner="t", outer="c"):
    column = {
        "width": 0.5,
        "align": "left",
        "valign": {"t": "top", "c": "center", "b": "bottom"}[outer],
        "content": [{"type": "paragraph", "content":[{"type":"text", "text":text}]}],
    }
    if height is not None:
        column["minipage"] = {
            "width": r".5\linewidth", "position": outer,
            "height": height, "inner_position": inner,
        }
    else:
        column["minipage"] = {"width": r".5\linewidth"}
    return column


def columns(*cols):
    return {"type": "columns", "columns": list(cols)}


def tree(*blocks):
    return {"type": "doc", "content": list(blocks)}


def docx_bytes():
    document = Document()
    document.add_paragraph("finalized formula payload")
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


def mapped_artifact(trees):
    """Prepare mapped frames while mocking the non-native completion steps."""
    def finalize(document, batch, equation_format="omml"):
        stream = io.BytesIO()
        document.save(stream)
        return stream.getvalue()

    with patch("doctree.write.docx_minipage_frames.finalize_math_document", side_effect=finalize), \
         patch("doctree.write.docx_minipage_frames.embed_document_fonts", side_effect=lambda data: data):
        return build_candidate(trees, figures={})


def replace_package_part(data, name, replacement):
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(output, "w") as target:
        for info in source.infolist():
            target.writestr(info, replacement if info.filename == name else source.read(info.filename))
    return output.getvalue()


class StubProvider:
    def __init__(self, status="verified_fit", *, report_transform=None, error=None):
        self.status = status
        self.report_transform = report_transform
        self.error = error
        self.calls = 0

    def measure(self, artifact):
        self.calls += 1
        if self.error:
            raise self.error
        report = ProviderReport(
            docx_sha256=artifact.docx_sha256,
            manifest_sha256=artifact.manifest.manifest_sha256,
            provider_name="test-double",
            provider_version="1",
            decisions=tuple(FrameDecision(frame.frame_id, self.status)
                            for frame in artifact.manifest.frames),
        )
        return self.report_transform(report) if self.report_transform else report


class DocxPreflightContractTests(unittest.TestCase):
    def test_deterministic_frame_ids_cover_nested_lists_tables_and_repeated_sources(self):
        nested = columns(minipage("nested table frame"))
        nested_table = {"type":"table", "rows":[[
            {"content":[nested]},
        ]]}
        nested_list = {"type":"list", "ordered":False, "items":[
            [columns(minipage("nested list frame"))],
        ]}
        source_tree = tree(
            columns(minipage("first"), minipage("natural", height=None, outer="t")),
            nested_table,
            nested_list,
            columns({"width":0.5, "content":[{"type":"paragraph", "content":[]}]}),
        )
        before = repr(source_tree)
        first = collect_frame_manifest([source_tree, source_tree])
        second = collect_frame_manifest([source_tree, source_tree])

        self.assertEqual(first, second)
        self.assertEqual(first.source_sha256, second.source_sha256)
        self.assertEqual(len(first.frames), 6)
        self.assertEqual(len({frame.frame_id for frame in first.frames}), 6)
        self.assertEqual(len({frame.source_path for frame in first.frames}), 6)
        self.assertTrue(any("rows" in frame.source_path for frame in first.frames))
        self.assertTrue(any("items" in frame.source_path for frame in first.frames))
        self.assertTrue(any(frame.source_path.startswith("/1/") for frame in first.frames))
        self.assertEqual(repr(source_tree), before)

    def test_only_explicit_supported_minipage_height_becomes_frame(self):
        source = tree(
            columns(minipage("height")),
            columns(minipage("natural minipage", height=None, outer="t")),
            columns({"width":0.5, "content":[{"type":"paragraph", "content":[]}]}),
        )
        manifest = collect_frame_manifest([source])
        self.assertEqual(len(manifest.frames), 1)
        frame = manifest.frames[0]
        self.assertAlmostEqual(frame.target_height_pt, 6 / 2.54 * 72, places=8)
        self.assertEqual(frame.width_reference, "linewidth")
        self.assertEqual(frame.width_ratio, 0.5)

        with self.assertRaises(UnsupportedPresentation):
            collect_frame_manifest([tree(columns(minipage("unsupported", inner="b")))])

        # The candidate contract still rejects unsupported height alignment,
        # while normal Word export supports it with natural row height.
        document = Document()
        add_blocks(document, source["content"], figures={})
        self.assertEqual(len(document.tables), 3)
        self.assertTrue(all(row.height is None for table in document.tables for row in table.rows))
        self.assertFalse(document.element.xpath(".//w:tblCaption"))
        self.assertFalse(document.element.xpath(".//w:tblDescription"))

    def test_manifest_is_frozen_and_source_changes_change_its_fingerprint(self):
        source = tree(columns(minipage("original")))
        manifest = collect_frame_manifest([source])
        original_digest = manifest.manifest_sha256
        source["content"][0]["columns"][0]["content"][0]["content"][0]["text"] = "edited"
        self.assertEqual(manifest.manifest_sha256, original_digest)
        with self.assertRaises(FrozenInstanceError):
            manifest.frames[0].target_height_pt = 1
        changed = collect_frame_manifest([source])
        self.assertNotEqual(changed.source_sha256, manifest.source_sha256)
        self.assertNotEqual(changed.manifest_sha256, manifest.manifest_sha256)

    def test_final_docx_bytes_are_bound_and_old_artifact_cannot_be_reused(self):
        source = tree(columns(minipage("same")))
        artifact = mapped_artifact([source])
        manifest = artifact.manifest
        original = artifact.docx_bytes
        changed = original + b"changed"
        provider = StubProvider()
        tampered = replace(artifact, docx_bytes=changed)
        with self.assertRaises(PreflightContractError):
            release_artifact(tampered, provider)
        self.assertEqual(provider.calls, 0)
        with self.assertRaises(PreflightContractError):
            freeze_artifact(bytearray(original), manifest)

        duplicate = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(original)) as source, zipfile.ZipFile(duplicate, "w") as target:
            for info in source.infolist():
                target.writestr(info.filename, source.read(info.filename))
            target.writestr("word/document.xml", source.read("word/document.xml"))
        with self.assertRaises(PreflightContractError):
            freeze_artifact(duplicate.getvalue(), manifest)

        valid = docx_bytes()
        invalid_parts = (
            ("[Content_Types].xml", b'<Wrong xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Wrong>'),
            ("_rels/.rels", b"this is not relationship XML"),
            ("_rels/.rels", b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://example.invalid/not-office-document" Target="word/document.xml"/></Relationships>'),
            ("word/document.xml", b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'),
            ("word/document.xml", b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/><w:body/></w:document>'),
        )
        for part, replacement in invalid_parts:
            with self.subTest(part=part, replacement=replacement[:32]):
                malformed = replace_package_part(valid, part, replacement)
                with self.assertRaises(PreflightContractError):
                    freeze_artifact(malformed, manifest)

        with self.assertRaises(PreflightContractError):
            collect_frame_manifest([{"type":"doc", "content":[{"type":"columns", "columns":[]}]}])

    def test_no_height_frames_release_unchanged_bytes_without_provider(self):
        source = tree(columns(minipage("natural", height=None, outer="t")))
        manifest = collect_frame_manifest([source])
        self.assertEqual(manifest.frames, ())
        original = docx_bytes()
        artifact = freeze_artifact(original, manifest)
        self.assertEqual(release_artifact(artifact), original)
        unused_provider = StubProvider(error=AssertionError("must not be called"))
        self.assertEqual(release_artifact(artifact, unused_provider), original)
        self.assertEqual(unused_provider.calls, 0)

    def test_missing_provider_errors_unknown_overflow_and_candidate_fail_closed(self):
        artifact = mapped_artifact([tree(columns(minipage("frame")))])
        with self.assertRaises(UnsupportedPresentation):
            release_artifact(artifact)
        for status in ("unknown", "overflow", "candidate_fit", "unmeasurable"):
            provider = StubProvider(status)
            with self.subTest(status=status), self.assertRaises(UnsupportedPresentation):
                release_artifact(artifact, provider)
            self.assertEqual(provider.calls, 1)
        provider = StubProvider(error=TimeoutError("native measurement timed out"))
        with self.assertRaises(UnsupportedPresentation):
            release_artifact(artifact, provider)

    def test_provider_report_must_cover_exact_manifest_and_artifact_once(self):
        artifact = mapped_artifact([tree(columns(minipage("left"), minipage("right")))])
        manifest = artifact.manifest
        expected = tuple(frame.frame_id for frame in manifest.frames)
        transforms = (
            lambda report: replace(report, docx_sha256="0" * 64),
            lambda report: replace(report, manifest_sha256="0" * 64),
            lambda report: replace(report, decisions=report.decisions[:-1]),
            lambda report: replace(report, decisions=report.decisions + (report.decisions[0],)),
            lambda report: replace(report, decisions=(
                FrameDecision("foreign-frame", "verified_fit"),) + report.decisions[1:]),
        )
        for transform in transforms:
            provider = StubProvider(report_transform=transform)
            with self.assertRaises(UnsupportedPresentation):
                release_artifact(artifact, provider)

        provider = StubProvider()
        self.assertEqual(release_artifact(artifact, provider), artifact.docx_bytes)
        self.assertEqual(provider.calls, 1)
        self.assertEqual(set(expected), {frame.frame_id for frame in manifest.frames})

    def test_provider_cannot_mutate_frozen_artifact_during_measurement(self):
        artifact = mapped_artifact([tree(columns(minipage("frame")))])

        class MutatingProvider(StubProvider):
            def measure(self, bound_artifact):
                report = super().measure(bound_artifact)
                object.__setattr__(bound_artifact, "docx_bytes", bound_artifact.docx_bytes + b"mutated")
                return report

        provider = MutatingProvider()
        with self.assertRaises(PreflightContractError):
            release_artifact(artifact, provider)


if __name__ == "__main__":
    unittest.main()
