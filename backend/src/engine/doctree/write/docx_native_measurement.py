"""Hash-bound, ID-based native Word measurement evidence (experimental).

No native application is launched here. Colored copies locate source frames;
the untouched, uncolored EXACT/shadow PDFs supply the actual raster comparison.
An operator receipt is local evidence, not signed attestation. A candidate is
never a release approval, glyph-fidelity proof or a watchdog implementation.
"""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import io
import json
import math
from pathlib import Path
import re
import zipfile

from docx.oxml.ns import qn
from lxml import etree

from .docx_minipage_frames import PREFIX
from .docx_preflight_contract import FrameManifest, FrameSpec, FrozenArtifact, freeze_artifact

PURPOSE = "examforge-native-measurement-v1"
VARIANTS = ("exact", "shadow", "exact_probe", "shadow_probe")
TOLERANCE_PT = .25
RASTER_DPI = 144
_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
_A4 = (210 / 25.4 * 72, 297 / 25.4 * 72)


class MeasurementError(ValueError):
    """Missing, inconsistent or unsupported measurement evidence."""


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _json(data):
    def pairs(items):
        value = {}
        for key, item in items:
            if key in value:
                raise MeasurementError("Duplicate JSON key")
            value[key] = item
        return value
    def invalid_constant(_):
        raise MeasurementError("Nonfinite JSON")
    try:
        value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=pairs,
                           parse_constant=invalid_constant)
        if not isinstance(value, dict):
            raise MeasurementError("Expected JSON object")
        return value
    except (UnicodeError, ValueError, TypeError) as exc:
        raise MeasurementError("Invalid JSON evidence") from exc


def _read(path):
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise MeasurementError("Missing evidence: " + str(path)) from exc


def _bound(root, descriptor):
    if not isinstance(descriptor, dict):
        raise MeasurementError("Missing evidence descriptor")
    relative, digest = descriptor.get("path"), descriptor.get("sha256")
    if (type(relative) is not str or not relative or "\\" in relative or ":" in relative
            or relative.startswith("/") or any(p in ("", ".", "..") for p in relative.split("/"))
            or type(digest) is not str or not re.fullmatch("[0-9a-f]{64}", digest)):
        raise MeasurementError("Unsafe evidence path or digest")
    root = Path(root).resolve()
    candidate = root.joinpath(*relative.split("/"))
    try:
        for item in (candidate, *candidate.parents):
            if item == root:
                break
            if item.is_symlink() or getattr(item, "is_junction", lambda: False)():
                raise MeasurementError("Reparse evidence path")
        resolved = candidate.resolve(strict=True)
        if not resolved.is_relative_to(root) or not resolved.is_file():
            raise MeasurementError("Evidence escapes its directory")
        raw = resolved.read_bytes()
    except OSError as exc:
        raise MeasurementError("Missing evidence file") from exc
    if _sha(raw) != digest:
        raise MeasurementError("Evidence hash mismatch: " + relative)
    return raw


def _root(data):
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        return etree.fromstring(package.read("word/document.xml"),
                                etree.XMLParser(resolve_entities=False, no_network=True))


def _frames(root):
    return {table.find("w:tblPr/w:tblCaption", _NS).get(qn("w:val"))[len(PREFIX):]: table
            for table in root.findall(".//w:tbl", _NS)
            if table.find("w:tblPr/w:tblCaption", _NS) is not None
            and table.find("w:tblPr/w:tblCaption", _NS).get(qn("w:val"), "").startswith(PREFIX)}


def _palette(artifact):
    used = {item.get(qn("w:fill"), "").upper() for item in _root(artifact.docx_bytes).findall(".//w:shd", _NS)}
    output = []
    for frame in artifact.manifest.frames:
        salt = 0
        while True:
            raw = hashlib.sha256((frame.frame_id + ":" + str(salt)).encode()).digest()
            rgb = "".join(f"{40 + byte % 176:02X}" for byte in raw[:3])
            if rgb not in used:
                break
            salt += 1
        used.add(rgb)
        output.append({"frame_id": frame.frame_id, "rgb": rgb,
                       "target_twips": round(frame.target_height_pt * 20),
                       "ancestor_frames": [other.frame_id for other in artifact.manifest.frames
                                           if frame.source_path.startswith(other.source_path + "/content/")]})
    return output


def _check_ancestors(original):
    root = _root(original)
    mapped = _frames(root)
    frame_rows = {table.find("w:tr", _NS) for table in mapped.values()}
    for table in mapped.values():
        for row in table.iterancestors(qn("w:tr")):
            if row not in frame_rows and any(height.get(qn("w:hRule")) == "exact"
                                             for height in row.findall("w:trPr/w:trHeight", _NS)):
                raise MeasurementError("Unmapped exact-height ancestor may hide frame overflow")


def _variant(original, specs, variant):
    if variant == "exact":
        return original
    root = _root(original)
    frames = _frames(root)
    for spec in specs:
        table = frames[spec["frame_id"]]
        if variant.startswith("shadow"):
            table.find("w:tr/w:trPr/w:trHeight", _NS).set(qn("w:hRule"), "atLeast")
        if variant.endswith("probe"):
            properties = table.find("w:tr/w:tc/w:tcPr", _NS)
            for old in list(properties.findall("w:shd", _NS)):
                properties.remove(old)
            shading = etree.Element(qn("w:shd"))
            for name, value in (("val", "clear"), ("color", "auto"), ("fill", spec["rgb"])):
                shading.set(qn("w:" + name), value)
            followers = {qn("w:" + name) for name in ("noWrap", "tcMar", "textDirection", "tcFitText", "vAlign", "hideMark", "headers", "cellIns", "cellDel", "cellMerge", "tcPrChange")}
            index = next((i for i, child in enumerate(properties) if child.tag in followers), len(properties))
            properties.insert(index, shading)
    document = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    result = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(original)) as source, zipfile.ZipFile(result, "w") as target:
        target.comment = source.comment
        for info in source.infolist():
            target.writestr(info, document if info.filename == "word/document.xml" else source.read(info.filename))
    return result.getvalue()


def _parts_equal(first, second):
    with zipfile.ZipFile(io.BytesIO(first)) as a, zipfile.ZipFile(io.BytesIO(second)) as b:
        return (a.namelist() == b.namelist() and a.comment == b.comment
                and all(a.read(name) == b.read(name) for name in a.namelist()))


def prepare_measurement(artifact: FrozenArtifact, output_dir) -> dict:
    """Freeze four measurement inputs; neither launch apps nor approve release."""
    if type(artifact) is not FrozenArtifact:
        raise MeasurementError("Expected frozen mapped artifact")
    checked = freeze_artifact(artifact.docx_bytes, artifact.manifest)
    if checked.docx_sha256 != artifact.docx_sha256 or not artifact.manifest.frames:
        raise MeasurementError("Changed or empty artifact")
    _check_ancestors(artifact.docx_bytes)
    specs = _palette(artifact)
    plan = {"version": 1, "purpose": PURPOSE, "prototype_only": True,
            "production_enabled": False, "manifest": asdict(artifact.manifest),
            "manifest_sha256": artifact.manifest.manifest_sha256,
            "artifact_sha256": artifact.docx_sha256, "frames": specs, "documents": {}}
    variants = {name: _variant(artifact.docx_bytes, specs, name) for name in VARIANTS}
    output = Path(output_dir)
    if output.exists():
        raise MeasurementError("Output exists; choose a new evidence directory")
    output.mkdir(parents=True)
    (output / "docs").mkdir()
    for name, raw in variants.items():
        relative = f"docs/{name}.docx"
        (output / relative).write_bytes(raw)
        plan["documents"][name] = {"path": relative, "sha256": _sha(raw)}
    (output / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return plan


def _manifest(value):
    try:
        if set(value) != {"source_sha256", "frames"} or not isinstance(value["frames"], list):
            raise MeasurementError("Invalid frame manifest")
        return FrameManifest(value["source_sha256"], tuple(FrameSpec(**frame) for frame in value["frames"]))
    except (TypeError, KeyError, ValueError) as exc:
        raise MeasurementError("Invalid frame manifest") from exc


def _pdf(data):
    import pymupdf
    document = None
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
        if document.is_encrypted or not len(document):
            raise MeasurementError("Unreadable native PDF")
        for page in document:
            if page.rotation or any(abs(a-b) > TOLERANCE_PT for a, b in zip((page.rect.width, page.rect.height), _A4)):
                raise MeasurementError("Only unrotated A4 portrait measurement is supported")
        return document
    except Exception as exc:
        if document is not None:
            document.close()
        raise MeasurementError("Unreadable or unsupported native PDF") from exc


def _geometry(data, specs):
    """Extract by unique ID color, not PDF drawing order or page number."""
    values = {item["frame_id"]: [] for item in specs}
    errors = {}
    colors = {item["frame_id"]: tuple(int(item["rgb"][i:i+2], 16) / 255 for i in (0, 2, 4)) for item in specs}
    with _pdf(data) as document:
        for number, page in enumerate(document):
            # Path bounds alone include invisible paint outside a PDF clip.
            # Extended drawing levels retain the surrounding clip/group scopes.
            try:
                drawings = page.get_drawings(extended=True)
            except TypeError as exc:
                raise MeasurementError("PDF engine lacks visible clipping context") from exc
            scopes = []
            for drawing in drawings:
                level = drawing.get("level")
                if type(level) is not int or level < 0:
                    raise MeasurementError("Missing PDF drawing nesting context")
                scopes = [scope for scope in scopes if scope[0] < level]
                if drawing.get("type") in ("clip", "group"):
                    shapes = drawing.get("items", [])
                    clip = None
                    if drawing.get("type") == "clip" and len(shapes) == 1 and shapes[0][0] == "re":
                        # A single rectangle has the same interior under the
                        # nonzero and even-odd rules. This does not extend to
                        # compound paths, whose holes must remain unsupported.
                        rectangle, scissor = shapes[0][1], drawing.get("scissor")
                        if (scissor is not None and
                                all(math.isfinite(v) for box in (rectangle, scissor)
                                    for v in (box.x0, box.y0, box.x1, box.y1)) and
                                rectangle.width > 0 and rectangle.height > 0 and
                                scissor.width > 0 and scissor.height > 0):
                            clip = rectangle & scissor
                    elif drawing.get("type") == "group":
                        bounds = drawing.get("rect")
                        opacity = drawing.get("opacity")
                        # Word wraps its page in an isolated, opaque Normal
                        # group. Recognize that bounded case, not arbitrary
                        # transparency, blend modes or nested groups.
                        if (level == 0 and bounds is not None and
                                type(opacity) in (int, float) and opacity == 1 and
                                drawing.get("blendmode") == "Normal" and
                                drawing.get("isolated") is True and
                                drawing.get("knockout") is False and
                                all(math.isfinite(v) for v in (bounds.x0, bounds.y0, bounds.x1, bounds.y1)) and
                                bounds.width > 0 and bounds.height > 0 and
                                all(abs(a-b) <= TOLERANCE_PT for a, b in zip(bounds, page.rect))):
                            clip = bounds
                    # Complex clips and all other transparency groups retain
                    # an unsupported scope for their frame paint.
                    scopes.append((level, clip))
                    continue
                fill = drawing.get("fill")
                if fill is None:
                    continue
                matches = [key for key, color in colors.items() if len(fill) == 3 and all(abs(a-b) < .002 for a, b in zip(fill, color))]
                for key in matches:
                    shapes = drawing.get("items", [])
                    if len(shapes) != 1 or shapes[0][0] != "re" or drawing.get("fill_opacity", 1) != 1:
                        errors[key] = "Ambiguous colored frame drawing"
                        continue
                    r = shapes[0][1]
                    if (not all(math.isfinite(v) for v in (r.x0, r.y0, r.x1, r.y1)) or
                            r.width <= 0 or r.height <= 0):
                        errors[key] = "Invalid colored frame bounds"
                        continue
                    if any(clip is None for _, clip in scopes):
                        errors[key] = "Frame paint is in an unsupported clip or group"
                        continue
                    # Word may repaint a child line just beyond its cell clip
                    # due to rounding. Measure only the visible intersection;
                    # never infer an unclipped frame from a hidden path bound.
                    for _, clip in scopes:
                        r = r & clip
                    if r.is_empty:
                        continue
                    if (not all(math.isfinite(v) for v in (r.x0, r.y0, r.x1, r.y1)) or r.width <= 0 or r.height <= 0
                            or r.x0 < -.25 or r.y0 < -.25 or r.x1 > page.rect.width+.25 or r.y1 > page.rect.height+.25):
                        errors[key] = "Frame outside visible page bounds"
                        continue
                    values[key].append({"page": number, "x0": r.x0, "y0": r.y0, "x1": r.x1, "y1": r.y1})
    def contains(a, b):
        return a["page"] == b["page"] and all((a[k] <= b[k]+.25 if k in ("x0", "y0") else a[k] >= b[k]-.25) for k in ("x0", "y0", "x1", "y1"))
    found = {}
    for key, rectangles in values.items():
        unique = []
        for item in sorted(rectangles, key=lambda r: (r["page"], -(r["x1"]-r["x0"])*(r["y1"]-r["y0"]))):
            if not any(item["page"] == other["page"] and all(abs(item[k]-other[k]) <= .25 for k in ("x0", "y0", "x1", "y1")) for other in unique):
                unique.append(item)
        maximal = [item for item in unique if not any(other is not item and contains(other, item) for other in unique)]
        if key in errors or len(maximal) != 1:
            errors.setdefault(key, "Missing, ambiguous or fragmented frame geometry")
        else:
            found[key] = maximal[0]
    return found, errors


def _crops(exact_data, shadow_data, first, second):
    """Render equal-sized uncolored crops at 144 DPI without resizing glyphs."""
    import pymupdf
    width, height = first["x1"]-first["x0"], first["y1"]-first["y0"]
    images = []
    for data, frame in ((exact_data, first), (shadow_data, second)):
        with _pdf(data) as source, pymupdf.open() as normalized:
            if frame["page"] >= len(source):
                raise MeasurementError("Probe frame page absent from uncolored PDF")
            clip = pymupdf.Rect(frame["x0"], frame["y0"], frame["x0"]+width, frame["y0"]+height)
            if not source[frame["page"]].rect.contains(clip):
                raise MeasurementError("Canonical crop outside uncolored page")
            page = normalized.new_page(width=width, height=height)
            page.show_pdf_page(page.rect, source, frame["page"], clip=clip, keep_proportion=True)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), colorspace=pymupdf.csRGB, alpha=False)
            images.append((pix.width, pix.height, pix.samples))
    return images[0] == images[1], {"exact_sha256": _sha(images[0][2]), "shadow_sha256": _sha(images[1][2]),
                                  "pixel_width": images[0][0], "pixel_height": images[0][1]}


def _context_errors(geometry, manifest):
    """Check source sibling topology and disallow unrelated painted overlap."""
    errors = {}
    def reject(ids, message):
        for key in ids:
            errors.setdefault(key, []).append(message)
    for index, first in enumerate(manifest.frames):
        if first.frame_id not in geometry:
            continue
        a = geometry[first.frame_id]
        for second in manifest.frames[index + 1:]:
            if second.frame_id not in geometry:
                continue
            b = geometry[second.frame_id]
            ids = (first.frame_id, second.frame_id)
            related = (first.source_path.startswith(second.source_path + "/content/") or
                       second.source_path.startswith(first.source_path + "/content/"))
            same_group = first.source_path.rsplit("/columns/", 1)[0] == second.source_path.rsplit("/columns/", 1)[0]
            if same_group and (a["page"] != b["page"] or a["x1"] > b["x0"]+.25):
                reject(ids, "Source sibling frames split pages, reversed order or overlap")
            if (not related and a["page"] == b["page"] and
                    min(a["x1"], b["x1"])-max(a["x0"], b["x0"]) > .25 and
                    min(a["y1"], b["y1"])-max(a["y0"], b["y0"]) > .25):
                reject(ids, "Unrelated source frames overlap")
    return errors


def _same_page_count(first, probe):
    with _pdf(first) as actual, _pdf(probe) as measured:
        if len(actual) != len(measured):
            raise MeasurementError("Probe and uncolored PDF page counts differ")


def evaluate_measurement(plan_path, receipt_path) -> dict:
    """Inspect bound operator PDFs. Never calls native software or releases DOCX."""
    plan_path, receipt_path = Path(plan_path), Path(receipt_path)
    plan_raw, receipt_raw = _read(plan_path), _read(receipt_path)
    plan, receipt = _json(plan_raw), _json(receipt_raw)
    try:
        if (type(plan.get("version")) is not int or plan["version"] != 1 or plan.get("purpose") != PURPOSE
                or plan.get("prototype_only") is not True or plan.get("production_enabled") is not False):
            raise MeasurementError("Unsupported measurement plan")
        manifest = _manifest(plan.get("manifest"))
        if not manifest.frames or manifest.manifest_sha256 != plan.get("manifest_sha256"):
            raise MeasurementError("Plan frame manifest changed")
        documents = plan.get("documents")
        if not isinstance(documents, dict) or set(documents) != set(VARIANTS):
            raise MeasurementError("Incomplete measurement inputs")
        inputs = {name: _bound(plan_path.parent, documents[name]) for name in VARIANTS}
        artifact = freeze_artifact(inputs["exact"], manifest)
        _check_ancestors(inputs["exact"])
        if artifact.docx_sha256 != plan.get("artifact_sha256") or plan.get("frames") != _palette(artifact):
            raise MeasurementError("Plan palette or artifact changed")
        for name in VARIANTS:
            if not _parts_equal(inputs[name], _variant(inputs["exact"], plan["frames"], name)):
                raise MeasurementError("Measurement copy has unexpected mutations")
        if (type(receipt.get("version")) is not int or receipt["version"] != 1 or receipt.get("purpose") != PURPOSE
                or receipt.get("provider") != "MicrosoftWord" or receipt.get("plan_sha256") != _sha(plan_raw)
                or "fatal_error" not in receipt or receipt["fatal_error"] is not None
                or any(type(receipt.get(key)) is not str or not receipt[key].strip() for key in ("word_version", "word_build"))):
            raise MeasurementError("Invalid native operator receipt")
        exports = receipt.get("exports")
        if not isinstance(exports, list) or len(exports) != 4 or any(not isinstance(item, dict) for item in exports):
            raise MeasurementError("Incomplete native exports")
        if sorted(item.get("variant", "") for item in exports) != sorted(VARIANTS):
            raise MeasurementError("Missing or duplicate native export variants")
        pdfs, descriptors = {}, {}
        for item in exports:
            variant = item["variant"]
            if (item.get("status") != "ok" or "error" not in item or item["error"] is not None
                    or item.get("doc_sha256") != documents[variant]["sha256"]):
                raise MeasurementError("Failed export or changed DOCX")
            descriptor = {"path": item.get("pdf_path"), "sha256": item.get("pdf_sha256")}
            pdfs[variant] = _bound(receipt_path.parent, descriptor)
            descriptors[variant] = descriptor
    except (TypeError, KeyError, ValueError, zipfile.BadZipFile, etree.XMLSyntaxError) as exc:
        raise MeasurementError("Invalid or inconsistent measurement evidence") from exc
    report = {"version": 1, "purpose": PURPOSE, "prototype_only": True, "production_enabled": False,
              "requires_native_visual_review": True, "plan_sha256": _sha(plan_raw), "receipt_sha256": _sha(receipt_raw),
              "artifact_sha256": artifact.docx_sha256, "manifest_sha256": manifest.manifest_sha256,
              "provider": {"name": "MicrosoftWord", "version": receipt["word_version"], "build": receipt["word_build"]},
              "tolerance_pt": TOLERANCE_PT, "raster_dpi": RASTER_DPI, "pdf_evidence": descriptors, "frames": [],
              "limitations": "Instrumented-copy geometry; not native glyph semantics, all outside-frame clipping, signed attestation or release approval."}
    try:
        shadow, shadow_errors = _geometry(pdfs["shadow_probe"], plan["frames"])
    except (MeasurementError, RuntimeError, ValueError) as exc:
        shadow, shadow_errors = {}, {frame.frame_id: str(exc) for frame in manifest.frames}
    exact, exact_errors = None, {}
    footprint_checked, footprint_error = False, None
    for spec in plan["frames"]:
        key = spec["frame_id"]
        row = {"frame_id": key, "status": "unmeasurable", "reason": shadow_errors.get(key, ""),
               "target_pt": spec["target_twips"]/20}
        report["frames"].append(row)
        if key not in shadow or key in shadow_errors:
            continue
        second = shadow[key]
        height = second["y1"]-second["y0"]
        row.update(shadow=second, shadow_growth_pt=height-row["target_pt"])
        if height > row["target_pt"]+.25:
            row.update(status="overflow", reason="AT_LEAST shadow exceeds source target")
            continue
        if height < row["target_pt"]-.25:
            row["reason"] = "AT_LEAST shadow unexpectedly shrank"
            continue
        if exact is None:
            try:
                exact, exact_errors = _geometry(pdfs["exact_probe"], plan["frames"])
            except (MeasurementError, RuntimeError, ValueError) as exc:
                exact, exact_errors = {}, {frame.frame_id: str(exc) for frame in manifest.frames}
        if key not in exact or key in exact_errors:
            row["reason"] = exact_errors.get(key, "Missing EXACT geometry")
            continue
        first = exact[key]
        row["exact"] = first
        row["deltas"] = {"exact_height_target_pt": first["y1"]-first["y0"]-row["target_pt"],
                         "width_pt": (second["x1"]-second["x0"])-(first["x1"]-first["x0"]),
                         **{k + "_pt": second[k]-first[k] for k in ("x0", "y0", "x1", "y1")}}
        if (abs(first["y1"]-first["y0"]-row["target_pt"]) > .25
                or first["page"] != second["page"]
                or any(abs(first[k]-second[k]) > .25 for k in ("x0", "y0", "x1", "y1"))):
            row["reason"] = "EXACT source height or EXACT/shadow placement differs"
            continue
        try:
            if not footprint_checked:
                try:
                    _same_page_count(pdfs["exact"], pdfs["exact_probe"])
                    _same_page_count(pdfs["shadow"], pdfs["shadow_probe"])
                except (MeasurementError, RuntimeError, ValueError) as exc:
                    footprint_error = str(exc)
                footprint_checked = True
            if footprint_error:
                raise MeasurementError(footprint_error)
            equal, hashes = _crops(pdfs["exact"], pdfs["shadow"], first, second)
            row["crop_hashes"] = hashes
            row["raster_equal"] = equal
            if not equal:
                row["reason"] = "Uncolored canonical frame pixels differ"
                continue
        except (MeasurementError, RuntimeError, ValueError) as exc:
            row["reason"] = str(exc)
            continue
        row.update(status="candidate_fit", reason="Source geometry and uncolored canonical pixels agree; visual review required")
    # Source nested frames must remain inside the measured source ancestor.
    rows = {row["frame_id"]: row for row in report["frames"]}
    for geometry in (shadow, exact or {}):
        for key, reasons in _context_errors(geometry, manifest).items():
            rows[key].setdefault("context_errors", []).extend(reasons)
            if rows[key]["status"] != "overflow":
                rows[key].update(status="unmeasurable", reason=reasons[0])
    for spec in plan["frames"]:
        row = rows[spec["frame_id"]]
        for ancestor_id in spec["ancestor_frames"]:
            ancestor = rows[ancestor_id]
            for variant in ("shadow", "exact"):
                child, parent = row.get(variant), ancestor.get(variant)
                if child is None or parent is None:
                    if row["status"] == "candidate_fit":
                        row.update(status="unmeasurable", reason="Missing ancestor geometry")
                elif (child["page"] != parent["page"] or child["x0"] < parent["x0"]-.25
                      or child["y0"] < parent["y0"]-.25 or child["x1"] > parent["x1"]+.25 or child["y1"] > parent["y1"]+.25):
                    row.setdefault("context_errors", []).append("Nested frame is outside source ancestor")
                    if row["status"] != "overflow":
                        row.update(status="unmeasurable", reason="Nested frame is outside source ancestor")
    statuses = {row["status"] for row in report["frames"]}
    report["status"] = "overflow" if "overflow" in statuses else ("candidate_fit" if statuses == {"candidate_fit"} else "unmeasurable")
    return report
