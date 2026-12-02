"""General ID-bound preflight evidence protocol tests; no native apps are run."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import pymupdf

from doctree.write.docx_minipage_frames import build_candidate
from doctree.write.docx_native_measurement import MeasurementError, evaluate_measurement, prepare_measurement


def sha(data):
    return hashlib.sha256(data).hexdigest()


def column(label, height="6cm"):
    return {
        "width": 0.5, "align": "left", "valign": "center",
        "minipage": {"width": r".5\linewidth", "position": "c", "height": height,
                     "inner_position": "t"},
        "content": [{"type": "paragraph", "content": [
            {"type": "text", "text": label + " payload"},
            {"type": "math", "tex": r"T_2^2+\frac{x_1}{y^2}=1"},
        ]}],
    }


def columns(*items):
    return {"type": "columns", "columns": list(items)}


def sources():
    inner = column("inner", height="4cm")
    nested = {"type": "table", "rows": [[{"content": [columns(inner)]}]]}
    outer = column("outer", height="10cm")
    outer["content"].append(nested)
    standalone = {"type": "table", "rows": [[{"content": [columns(column("nested-table"))]}]]}
    listed = {"type": "list", "ordered": False, "items": [[columns(column("listed"))]]}
    # Five IDs across a sibling group, a true nested frame, and nested blocks.
    return [{"type": "doc", "content": [columns(outer, column("right"))]},
            {"type": "doc", "content": [standalone]},
            {"type": "doc", "content": [listed]}]


def serialize_doc(document, batch, equation_format="omml"):
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


def build_artifact():
    source = sources()
    with patch("doctree.write.docx_minipage_frames.finalize_math_document", side_effect=serialize_doc), \
            patch("doctree.write.docx_minipage_frames.embed_document_fonts", side_effect=lambda data: data):
        artifact = build_candidate(source, figures={})
    return artifact


def with_opaque_parts(artifact):
    output = io.BytesIO()
    parts = {"word/embeddings/oleObject1.bin": b"MTEF sentinel\x00", "word/media/image_eq1.wmf": b"WMF sentinel\x00"}
    with zipfile.ZipFile(io.BytesIO(artifact.docx_bytes)) as source, zipfile.ZipFile(output, "w") as target:
        for info in source.infolist():
            target.writestr(info, source.read(info.filename))
        for name, data in parts.items():
            target.writestr(name, data)
    data = output.getvalue()
    return replace(artifact, docx_bytes=data, docx_sha256=sha(data)), parts


def make_pdfs(plan, native_dir, *, grown=False, different_shadow_pixels=False,
              ambiguous_frame=None, omit_probe_frame=None, landscape=False,
              overlap_unrelated=False, split_siblings=False,
              reverse_siblings=False, probe_page_count_mismatch=False,
              out_of_bounds_frame=None, duplicate_frame_page=False,
              rotated=False, probe_fill_opacity=1):
    """Create hash-bound synthetic A4 PDFs exercising the evaluator, not Word."""
    native_dir.mkdir(parents=True, exist_ok=True)
    width, page_height = ((842, 595) if landscape else (595.276, 841.89))
    frames = plan["frames"]
    colors = {frame["frame_id"]: tuple(bytes.fromhex(frame["rgb"])) for frame in frames}
    rects = {}
    for index, frame in enumerate(frames):
        # Two columns per page, several rows; this exercises more than one page.
        page = index // 2
        x = 35 + (index % 2) * 275
        y = 45 + ((index // 2) % 2) * 300
        h = frame["target_twips"] / 20
        rects[frame["frame_id"]] = (page, pymupdf.Rect(x, y, x + 240, y + h))

    siblings = [item for item in plan["manifest"]["frames"] if item["group_column_count"] == 2]
    siblings.sort(key=lambda item: int(item["source_path"].rsplit("/", 1)[-1]))
    if len(siblings) == 2:
        first_id, second_id = (item["frame_id"] for item in siblings)
        first_page, first_rect = rects[first_id]
        second_page, second_rect = rects[second_id]
        rects[first_id] = (0, pymupdf.Rect(35, 45, 275, 45 + first_rect.height))
        rects[second_id] = (0, pymupdf.Rect(310, 45, 550, 45 + second_rect.height))
        first_page, first_rect = rects[first_id]
        second_page, second_rect = rects[second_id]
        if split_siblings:
            rects[second_id] = (first_page + 1, second_rect)
        elif reverse_siblings:
            rects[first_id] = (first_page, pymupdf.Rect(second_rect.x0, first_rect.y0,
                                                        second_rect.x1, first_rect.y1))
            rects[second_id] = (second_page, pymupdf.Rect(first_rect.x0, second_rect.y0,
                                                          first_rect.x1, second_rect.y1))

    for frame in frames:
        ancestors = frame.get("ancestor_frames", [])
        if ancestors:
            parent_page, parent_rect = rects[ancestors[0]]
            height = frame["target_twips"] / 20
            rects[frame["frame_id"]] = (parent_page, pymupdf.Rect(
                parent_rect.x0 + 20, parent_rect.y0 + 60,
                parent_rect.x1 - 20, parent_rect.y0 + 60 + height))

    if overlap_unrelated:
        # Frames from two unrelated singleton source groups deliberately share
        # a rectangle. Their IDs/colors remain distinct and measurable.
        rects[frames[3]["frame_id"]] = rects[frames[2]["frame_id"]]

    exports = []
    for variant in ("exact", "shadow", "exact_probe", "shadow_probe"):
        document = pymupdf.open()
        max_page = max((p for p, _ in rects.values()), default=0)
        extra_page = 1 if probe_page_count_mismatch and variant == "exact_probe" else 0
        for page_no in range(max_page + 1 + extra_page):
            page = document.new_page(width=width, height=page_height)
            if rotated:
                page.set_rotation(90)
            for index, frame in enumerate(frames):
                frame_id = frame["frame_id"]
                target_page, exact_rect = rects[frame_id]
                if target_page != page_no:
                    continue
                rect = exact_rect
                if grown and index == 1 and variant in ("shadow", "shadow_probe"):
                    rect = pymupdf.Rect(exact_rect.x0, exact_rect.y0,
                                        exact_rect.x1, exact_rect.y1 + 80)
                # The color probe paints only instrumented copies. Exact and
                # shadow PDFs carry identical black content unless mutated.
                if variant.endswith("probe"):
                    color = tuple(c / 255 for c in colors[frame_id])
                    # For the overflow case, omit the exact-probe frame only;
                    # a missing shadow probe cannot establish shadow growth.
                    if frame_id != omit_probe_frame or variant == "shadow_probe":
                        probe_rect = rect
                        if frame_id == out_of_bounds_frame:
                            probe_rect = pymupdf.Rect(-10, rect.y0, rect.x1, rect.y1)
                        if frame_id == ambiguous_frame:
                            left = pymupdf.Rect(probe_rect.x0, probe_rect.y0, probe_rect.x0 + probe_rect.width / 2, probe_rect.y1)
                            right = pymupdf.Rect(probe_rect.x0 + probe_rect.width / 2, probe_rect.y0, probe_rect.x1, probe_rect.y1)
                            page.draw_rect(left, color=color, fill=color, fill_opacity=probe_fill_opacity, overlay=True)
                            page.draw_rect(right, color=color, fill=color, fill_opacity=probe_fill_opacity, overlay=True)
                        else:
                            page.draw_rect(probe_rect, color=color, fill=color,
                                           fill_opacity=probe_fill_opacity, overlay=True)
                if variant in ("exact", "shadow"):
                    page.draw_rect(rect, color=(0, 0, 0), width=0.7, overlay=True)
                txt = frame_id + " T2^2 + x1/y2 = 1"
                if different_shadow_pixels and variant == "shadow":
                    txt = frame_id + " T2^2 + BAD = 1"
                page.insert_text((rect.x0 + 6, rect.y0 + 20), txt, fontsize=8, color=(0, 0, 0))
            if variant.endswith("probe") and duplicate_frame_page and page_no == max_page:
                frame_id = frames[0]["frame_id"]
                target_page, rect = rects[frame_id]
                if target_page != page_no:
                    color = tuple(c / 255 for c in colors[frame_id])
                    page.draw_rect(rect, color=color, fill=color, overlay=True)
        path = native_dir / (variant + ".pdf")
        document.save(path)
        document.close()
        exports.append({"variant": variant, "doc_sha256": plan["documents"][variant]["sha256"],
                        "pdf_path": path.name, "pdf_sha256": sha(path.read_bytes()),
                        "status": "ok", "error": None})
    receipt = {"version": 1, "purpose": plan["purpose"], "provider": "MicrosoftWord",
               "word_version": "16.0", "word_build": "unit synthetic", "plan_sha256": sha((plan["plan_path"]).encode()) if "plan_path" in plan else None,
               "fatal_error": None, "exports": exports}
    return receipt


def clip_pdf_content(path):
    """Clip every page content stream to a tiny region without removing paint ops."""
    with pymupdf.open(path) as document:
        for page in document:
            for xref in page.get_contents():
                original = document.xref_stream(xref)
                document.update_stream(xref, b"q\n0 0 10 10 re W n\n" + original + b"\nQ")
        return document.tobytes(garbage=4, deflate=False)


def add_pdf_scopes(path, *, clip_ops=None):
    """Add real page transparency/clip scopes to a synthetic PDF fixture."""
    with pymupdf.open(path) as document:
        for page in document:
            # A real page-level PDF transparency group. PyMuPDF exposes this
            # as the level-0 group scope after reopening the serialized file.
            document.xref_set_key(
                page.xref, "Group",
                "<< /S /Transparency /CS /DeviceRGB /I true /K false >>",
            )
            if clip_ops is not None:
                for xref in page.get_contents():
                    original = document.xref_stream(xref)
                    wrapped = b"q\n" + clip_ops.encode("ascii") + b"\nW* n\n" + original + b"\nQ"
                    document.update_stream(xref, wrapped)
        return document.tobytes(garbage=4, deflate=False)


def add_clipped_same_color_repaint(path, rgb):
    """Add a harmless, same-color child paint clipped inside the full frame."""
    color = tuple(int(rgb[index:index + 2], 16) / 255 for index in (0, 2, 4))
    with pymupdf.open(path) as document:
        page = document[0]
        frame = next(drawing["items"][0][1] for drawing in page.get_drawings(extended=True)
                     if drawing.get("fill") is not None and
                     all(abs(a - b) < .002 for a, b in zip(drawing["fill"], color)))
        # PDF content coordinates use a bottom-left origin; put a 10pt square
        # well inside the frame, then paint that same square in the child clip.
        x, y = frame.x0 + 5, page.rect.height - frame.y1 + 5
        rgb_text = " ".join(f"{channel:.8f}" for channel in color)
        stream = (f"\nq\n{x:.4f} {y:.4f} 10 10 re W n\n"
                  f"{rgb_text} rg\n{x:.4f} {y:.4f} 10 10 re f\nQ\n").encode("ascii")
        content = page.get_contents()[-1]
        document.update_stream(content, document.xref_stream(content) + stream)
        return document.tobytes(garbage=4, deflate=False)


class NativeMeasurementProtocolTests(unittest.TestCase):
    def prepare(self, root, artifact=None):
        artifact = artifact or build_artifact()
        output = root / "prepared"
        plan = prepare_measurement(artifact, output)
        plan["plan_path"] = str(output / "plan.json")
        return plan, output

    def test_prepare_binds_four_artifacts_for_more_than_two_ids_and_preserves_opaque_parts(self):
        artifact, parts = with_opaque_parts(build_artifact())
        with TemporaryDirectory() as temporary:
            plan, out = self.prepare(Path(temporary), artifact)
            self.assertEqual(len(plan["frames"]), 5)
            self.assertEqual(len({frame["frame_id"] for frame in plan["frames"]}), 5)
            inner = next(frame for frame in plan["frames"] if frame["ancestor_frames"])
            self.assertEqual(len(inner["ancestor_frames"]), 1)
            self.assertEqual(set(plan["documents"]), {"exact", "shadow", "exact_probe", "shadow_probe"})
            for variant in plan["documents"]:
                payload = (out / plan["documents"][variant]["path"]).read_bytes()
                self.assertEqual(sha(payload), plan["documents"][variant]["sha256"])
                with zipfile.ZipFile(io.BytesIO(payload)) as package:
                    self.assertEqual({name: package.read(name) for name in parts}, parts)

    def test_prepare_refuses_existing_output_and_does_not_change_source_artifact(self):
        artifact = build_artifact()
        original = artifact.docx_bytes
        with TemporaryDirectory() as temporary:
            out = Path(temporary) / "prepared"
            out.mkdir()
            with self.assertRaises((MeasurementError, FileExistsError)):
                prepare_measurement(artifact, out)
        self.assertEqual(artifact.docx_bytes, original)

    def test_four_variant_native_receipt_accepts_multiframe_multipage_candidate(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan, out = self.prepare(root)
            native = root / "native"
            receipt = make_pdfs(plan, native)
            receipt["plan_sha256"] = sha((out / "plan.json").read_bytes())
            (native / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
            report = evaluate_measurement(out / "plan.json", native / "receipt.json")
            self.assertEqual(report["status"], "candidate_fit")
            self.assertEqual(len(report["frames"]), 5)
            self.assertTrue(all(frame["status"] == "candidate_fit" for frame in report["frames"]))
            self.assertTrue(all(frame.get("raster_equal") is True for frame in report["frames"]))
            self.assertFalse(report["production_enabled"])
            self.assertNotIn("verified_fit", json.dumps(report))

    def test_word_page_group_and_even_odd_clip_are_measured_only_when_scope_is_safe(self):
        def evaluate_case(root, *, clip_ops="0 0 595.276 841.89 re",
                          fill_opacity=1, child_repaint=False, group_override=None):
            plan, out = self.prepare(root)
            native = root / "native"
            receipt = make_pdfs(plan, native, probe_fill_opacity=fill_opacity)
            for export in receipt["exports"]:
                pdf_path = native / export["pdf_path"]
                scoped = add_pdf_scopes(pdf_path, clip_ops=clip_ops)
                if child_repaint and export["variant"].endswith("probe"):
                    scoped_path = native / ("scoped_" + export["pdf_path"])
                    scoped_path.write_bytes(scoped)
                    scoped = add_clipped_same_color_repaint(scoped_path, plan["frames"][0]["rgb"])
                pdf_path.write_bytes(scoped)
                export["pdf_sha256"] = sha(scoped)
            receipt["plan_sha256"] = sha((out / "plan.json").read_bytes())
            receipt_path = native / "receipt.json"
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            if group_override is None:
                return evaluate_measurement(out / "plan.json", receipt_path)
            original = pymupdf.Page.get_drawings

            def override_group(page, *args, **kwargs):
                drawings = original(page, *args, **kwargs)
                for drawing in drawings:
                    if drawing.get("type") == "group" and drawing.get("level") == 0:
                        drawing.update(group_override)
                return drawings

            # PyMuPDF normalizes page-group properties in the PDF parser; this
            # narrowly varies exposed scope metadata while retaining the real
            # serialized Word-like PDF and all real drawing geometry.
            with patch.object(pymupdf.Page, "get_drawings", new=override_group):
                return evaluate_measurement(out / "plan.json", receipt_path)

        with TemporaryDirectory() as temporary:
            accepted = evaluate_case(Path(temporary))
            self.assertEqual(accepted["status"], "candidate_fit")
            self.assertTrue(all(frame["status"] == "candidate_fit" for frame in accepted["frames"]))

        # A full-page even-odd rectangle is a harmless clip; a small rectangle
        # or a compound rectangle with a hole can hide part of a measured frame.
        rejected_scopes = (
            {"clip_ops": "0 0 10 10 re"},
            # This single rectangle hides part of a frame's vertical extent.
            {"clip_ops": "0 0 595.276 750 re"},
            {"clip_ops": "0 0 595.276 841.89 re 50 55 20 20 re"},
            {"fill_opacity": .5},
            {"group_override": {"blendmode": "Multiply"}},
            {"group_override": {"opacity": .5}},
            {"group_override": {"knockout": True}},
            {"group_override": {"isolated": None}},
        )
        for options in rejected_scopes:
            with self.subTest(options=options), TemporaryDirectory() as temporary:
                report = evaluate_case(Path(temporary), **options)
                self.assertEqual(report["status"], "unmeasurable")

        with TemporaryDirectory() as temporary:
            repaint = evaluate_case(Path(temporary), child_repaint=True)
            self.assertEqual(repaint["status"], "candidate_fit")

    def test_shadow_growth_detects_overflow_before_exact_probe_is_required(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan, out = self.prepare(root)
            native = root / "native"
            receipt = make_pdfs(plan, native, grown=True, omit_probe_frame=plan["frames"][1]["frame_id"])
            receipt["plan_sha256"] = sha((out / "plan.json").read_bytes())
            (native / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
            report = evaluate_measurement(out / "plan.json", native / "receipt.json")
            status = {frame["frame_id"]: frame["status"] for frame in report["frames"]}
            self.assertEqual(status[plan["frames"][1]["frame_id"]], "overflow")
            self.assertEqual(report["status"], "overflow")

    def test_actual_uncolored_pdf_pixels_are_compared_not_receipt_claim(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan, out = self.prepare(root)
            native = root / "native"
            receipt = make_pdfs(plan, native, different_shadow_pixels=True)
            receipt["plan_sha256"] = sha((out / "plan.json").read_bytes())
            (native / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
            report = evaluate_measurement(out / "plan.json", native / "receipt.json")
            self.assertEqual(report["status"], "unmeasurable")
            self.assertTrue(any(frame["status"] == "unmeasurable" for frame in report["frames"]))

    def test_fragmented_geometry_and_landscape_pdf_are_unmeasurable(self):
        for options in ({"ambiguous_frame": "first"}, {"landscape": True},
                        {"rotated": True}, {"duplicate_frame_page": True},
                        {"out_of_bounds_frame": "first"}, {"clip_probes": True}):
            with self.subTest(options=options), TemporaryDirectory() as temporary:
                root = Path(temporary)
                plan, out = self.prepare(root)
                native = root / "native"
                frame_id = plan["frames"][0]["frame_id"]
                opts = dict(options)
                if opts.get("ambiguous_frame"):
                    opts["ambiguous_frame"] = frame_id
                if opts.get("out_of_bounds_frame"):
                    opts["out_of_bounds_frame"] = frame_id
                clip_probes = opts.pop("clip_probes", False)
                receipt = make_pdfs(plan, native, **opts)
                if clip_probes:
                    for export in receipt["exports"]:
                        if export["variant"] in ("exact_probe", "shadow_probe"):
                            pdf_path = native / export["pdf_path"]
                            pdf_path.write_bytes(clip_pdf_content(pdf_path))
                            export["pdf_sha256"] = sha(pdf_path.read_bytes())
                receipt["plan_sha256"] = sha((out / "plan.json").read_bytes())
                (native / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
                report = evaluate_measurement(out / "plan.json", native / "receipt.json")
                self.assertEqual(report["status"], "unmeasurable")

    def test_source_group_geometry_rejects_overlap_split_and_reversed_siblings(self):
        cases = ("overlap_unrelated", "split_siblings", "reverse_siblings")
        for case in cases:
            with self.subTest(case=case), TemporaryDirectory() as temporary:
                root = Path(temporary)
                plan, out = self.prepare(root)
                native = root / "native"
                receipt = make_pdfs(plan, native, **{case: True})
                receipt["plan_sha256"] = sha((out / "plan.json").read_bytes())
                (native / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
                report = evaluate_measurement(out / "plan.json", native / "receipt.json")
                self.assertEqual(report["status"], "unmeasurable")

    def test_probe_and_uncolored_variant_page_count_mismatch_is_unmeasurable(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan, out = self.prepare(root)
            native = root / "native"
            receipt = make_pdfs(plan, native, probe_page_count_mismatch=True)
            receipt["plan_sha256"] = sha((out / "plan.json").read_bytes())
            (native / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
            report = evaluate_measurement(out / "plan.json", native / "receipt.json")
            self.assertEqual(report["status"], "unmeasurable")

    def test_plan_receipt_hash_missing_variant_and_path_tampering_fail_closed(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan, out = self.prepare(root)
            native = root / "native"
            receipt = make_pdfs(plan, native)
            receipt["plan_sha256"] = sha((out / "plan.json").read_bytes())
            receipt_path = native / "receipt.json"
            plan_path = out / "plan.json"

            mutations = []
            wrong_plan = dict(receipt, plan_sha256="0" * 64)
            mutations.append((wrong_plan, "plan"))
            missing = dict(receipt, exports=receipt["exports"][:-1])
            mutations.append((missing, "missing"))
            path_escape = json.loads(json.dumps(receipt))
            path_escape["exports"][0]["pdf_path"] = "../escape.pdf"
            mutations.append((path_escape, "path"))
            hash_error = json.loads(json.dumps(receipt))
            hash_error["exports"][0]["pdf_sha256"] = "0" * 64
            mutations.append((hash_error, "pdf-hash"))
            wrong_doc = json.loads(json.dumps(receipt))
            wrong_doc["exports"][0]["doc_sha256"] = "0" * 64
            mutations.append((wrong_doc, "docx-hash"))
            for bad, label in mutations:
                with self.subTest(label=label):
                    receipt_path.write_text(json.dumps(bad), encoding="utf-8")
                    with self.assertRaises(MeasurementError):
                        evaluate_measurement(plan_path, receipt_path)

            receipt_path.write_text(
                json.dumps(receipt).replace('"version": 1', '"version": 1, "version": 1', 1),
                encoding="utf-8",
            )
            with self.assertRaises(MeasurementError):
                evaluate_measurement(plan_path, receipt_path)

    def test_palette_collision_in_plan_is_rejected(self):
        with TemporaryDirectory() as temporary:
            plan, out = self.prepare(Path(temporary))
            path = out / "plan.json"
            plan["frames"][1]["rgb"] = plan["frames"][0]["rgb"]
            path.write_text(json.dumps(plan), encoding="utf-8")
            receipt = Path(temporary) / "receipt.json"
            receipt.write_text("{}", encoding="utf-8")
            with self.assertRaises(MeasurementError):
                evaluate_measurement(path, receipt)


if __name__ == "__main__":
    unittest.main()
