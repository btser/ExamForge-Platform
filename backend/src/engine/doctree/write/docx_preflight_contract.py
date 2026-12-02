"""Experimental Word preflight contract; not connected to the exporter.

IDs identify source-manifest locations. The explicit experimental builder maps
them to OOXML frame markers; IDs are not PDF geometry, and this module does not
implement a native measurement provider.
The default writer's minipage guard remains in force. A provider is trusted local
code, not a signed attestation. It must enforce its own bounded runtime; the
release gate catches TimeoutError but cannot interrupt a stuck provider.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import io
import json
import math
import posixpath
import re
from typing import Protocol, Sequence
import zipfile

from lxml import etree

from ..minipage_layout import derive_minipage_box_intent
from ..read.tex_presentation import UnsupportedPresentation
from ..schema import validate


class PreflightContractError(ValueError):
    """Invalid source, artifact, or provider contract."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(value) -> bytes:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise PreflightContractError("Source must be finite JSON data") from exc


def _digest(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


@dataclass(frozen=True)
class FrameSpec:
    frame_id: str
    source_path: str
    column_sha256: str
    target_height_pt: float
    outer_position: str
    inner_position: str
    width_reference: str
    width_ratio: float
    group_column_count: int = 1


@dataclass(frozen=True)
class FrameManifest:
    source_sha256: str
    frames: tuple[FrameSpec, ...]

    @property
    def manifest_sha256(self) -> str:
        _validate_manifest(self)
        return _sha(_canonical(asdict(self)))


def _frame_id(path: str) -> str:
    return "efmp_" + _sha(path.encode("utf-8"))[:24]


def _validate_manifest(manifest):
    if (type(manifest) is not FrameManifest or not _digest(manifest.source_sha256)
            or type(manifest.frames) is not tuple):
        raise PreflightContractError("Invalid immutable frame manifest")
    ids = set()
    paths = set()
    for frame in manifest.frames:
        if (type(frame) is not FrameSpec or type(frame.source_path) is not str
                or not re.fullmatch(r"/[0-9]+(?:/(?:content|columns|items|rows|[0-9]+))+", frame.source_path)
                or frame.frame_id != _frame_id(frame.source_path)
                or frame.frame_id in ids or frame.source_path in paths
                or not _digest(frame.column_sha256)
                or type(frame.target_height_pt) not in (int, float)
                or not math.isfinite(frame.target_height_pt) or frame.target_height_pt <= 0
                or frame.outer_position != "c" or frame.inner_position not in ("t", "c")
                or frame.width_reference not in ("linewidth", "textwidth")
                or type(frame.width_ratio) not in (int, float)
                or not math.isfinite(frame.width_ratio) or not 0 < frame.width_ratio <= 1):
            raise PreflightContractError("Invalid or unsupported source frame")
        if (type(frame.group_column_count) is not int or frame.group_column_count < 1 or
                int(frame.source_path.rsplit("/", 1)[-1]) >= frame.group_column_count):
            raise PreflightContractError("Invalid source column group size")
        ids.add(frame.frame_id)
        paths.add(frame.source_path)


def collect_frame_manifest(trees: Sequence[dict]) -> FrameManifest:
    """Snapshot ordered complete TreeDocs without mutating caller data.

    Nested table cells, lists, and columns are visited. Natural-height minipages
    and ordinary columns are not height frames. Only the currently bounded
    height semantics are accepted; representing a frame does not enable it.
    """
    if not isinstance(trees, (list, tuple)):
        raise PreflightContractError("Expected ordered complete TreeDocs")
    source_bytes = _canonical(trees)
    # Snapshot before walking: later caller mutations cannot alter the manifest.
    snapshot = json.loads(source_bytes)
    for tree in snapshot:
        try:
            errors = validate(tree)
        except (AttributeError, TypeError, ValueError, RecursionError) as exc:
            raise PreflightContractError("Malformed TreeDoc") from exc
        if errors:
            raise PreflightContractError("Invalid TreeDoc: " + "; ".join(errors[:3]))
    frames = []

    def visit(value, path):
        if isinstance(value, dict):
            if value.get("type") == "columns":
                for index, column in enumerate(value["columns"]):
                    intent = derive_minipage_box_intent(column)
                    location = f"{path}/columns/{index}"
                    if intent is not None and intent.height_points is not None:
                        if (intent.outer_position != "c" or intent.inner_position not in ("t", "c")
                            or intent.spec.width.reference not in ("linewidth", "textwidth")):
                            raise UnsupportedPresentation("Word preflight chưa hỗ trợ cấu hình minipage này")
                        frames.append(FrameSpec(_frame_id(location), location, _sha(_canonical(column)),
                                            intent.height_points, intent.outer_position,
                                            intent.inner_position, intent.spec.width.reference,
                                            float(column["width"]), len(value["columns"])))
                    visit(column, location)
                return
            for key, child in value.items():
                visit(child, f"{path}/{key}")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                visit(child, f"{path}/{index}")

    for index, tree in enumerate(snapshot):
        visit(tree, f"/{index}")
    result = FrameManifest(_sha(source_bytes), tuple(frames))
    _validate_manifest(result)
    return result


def _validate_docx(data):
    if type(data) is not bytes:
        raise PreflightContractError("Final DOCX must be immutable bytes")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            names = package.namelist()
            if len(names) != len(set(names)):
                raise PreflightContractError("DOCX contains duplicate package parts")
            required = {"[Content_Types].xml", "_rels/.rels", "word/document.xml"}
            if not required.issubset(names):
                raise PreflightContractError("Missing DOCX package parts")
            if any(name.startswith(("/", "\\")) or "\\" in name or
                   any(part in (".", "..") for part in name.split("/")) for name in names):
                raise PreflightContractError("Unsafe DOCX package part")
            parser = etree.XMLParser(resolve_entities=False, no_network=True)
            document = etree.fromstring(package.read("word/document.xml"), parser)
            content_types = etree.fromstring(package.read("[Content_Types].xml"), parser)
            relationships = etree.fromstring(package.read("_rels/.rels"), parser)
            word_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
            types_ns = "http://schemas.openxmlformats.org/package/2006/content-types"
            rels_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
            office_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
            if (document.tag != f"{{{word_ns}}}document" or
                    len(document.findall(f"{{{word_ns}}}body")) != 1):
                raise PreflightContractError("Package is not a Word document")
            if content_types.tag != f"{{{types_ns}}}Types":
                raise PreflightContractError("Invalid content types root")
            main_types = [item for item in content_types if item.get("PartName") == "/word/document.xml"]
            if (len(main_types) != 1 or main_types[0].tag != f"{{{types_ns}}}Override" or
                    main_types[0].get("ContentType") !=
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"):
                raise PreflightContractError("Invalid Word main content type")
            if relationships.tag != f"{{{rels_ns}}}Relationships":
                raise PreflightContractError("Invalid package relationships root")
            main_rels = [item for item in relationships if item.get("Type") == office_rel]
            if (len(main_rels) != 1 or main_rels[0].tag != f"{{{rels_ns}}}Relationship" or
                    main_rels[0].get("TargetMode", "Internal") != "Internal"):
                raise PreflightContractError("Expected one internal Word main relationship")
            target = main_rels[0].get("Target", "")
            if (not target or any(char in target for char in ("\\", ":", "?", "#")) or
                    target.startswith("//") or posixpath.normpath(target).lstrip("/") != "word/document.xml"):
                raise PreflightContractError("Word main relationship has an invalid target")
    except (zipfile.BadZipFile, KeyError, etree.XMLSyntaxError, RuntimeError, OSError) as exc:
        raise PreflightContractError("Unreadable DOCX package") from exc


@dataclass(frozen=True)
class FrozenArtifact:
    docx_bytes: bytes
    docx_sha256: str
    manifest: FrameManifest


def freeze_artifact(final_docx: bytes, manifest: FrameManifest) -> FrozenArtifact:
    """Bind bytes AFTER formula conversion, reflow and font embedding.

    Framed artifacts require matching OOXML and the builder's lifecycle stamps.
    This does not perform the steps or independently attest that trusted code ran
    them. No package bytes change.
    """
    _validate_docx(final_docx)
    _validate_manifest(manifest)
    from .docx_minipage_frames import validate_frame_mapping
    validate_frame_mapping(final_docx, manifest)
    return FrozenArtifact(final_docx, _sha(final_docx), manifest)


@dataclass(frozen=True)
class FrameDecision:
    frame_id: str
    status: str


@dataclass(frozen=True)
class ProviderReport:
    docx_sha256: str
    manifest_sha256: str
    provider_name: str
    provider_version: str
    decisions: tuple[FrameDecision, ...]


class PreflightProvider(Protocol):
    """Trusted local provider; implementation must bound its native runtime."""

    def measure(self, artifact: FrozenArtifact) -> ProviderReport: ...


def release_artifact(artifact: FrozenArtifact, provider: PreflightProvider | None = None) -> bytes:
    """Fail closed; this experimental gate is not called by the exporter.

    verified_fit is an explicit provider contract, not an automatic promotion of
    the prototype's candidate_fit. A positive mocked provider tests wiring only.
    """
    if type(artifact) is not FrozenArtifact:
        raise PreflightContractError("Expected frozen DOCX artifact")
    checked = freeze_artifact(artifact.docx_bytes, artifact.manifest)
    if not _digest(artifact.docx_sha256) or checked.docx_sha256 != artifact.docx_sha256:
        raise PreflightContractError("Frozen DOCX hash mismatch")
    if not artifact.manifest.frames:
        return artifact.docx_bytes
    if provider is None:
        raise UnsupportedPresentation("Minipage có chiều cao cần provider preflight Word đã kiểm chứng")
    bound_manifest_sha256 = artifact.manifest.manifest_sha256
    try:
        report = provider.measure(artifact)
    except Exception as exc:
        raise UnsupportedPresentation("Provider preflight Word thất bại hoặc hết thời gian") from exc
    if (type(report) is not ProviderReport or report.docx_sha256 != checked.docx_sha256
            or report.manifest_sha256 != bound_manifest_sha256
            or type(report.provider_name) is not str or not report.provider_name.strip()
            or type(report.provider_version) is not str or not report.provider_version.strip()
            or type(report.decisions) is not tuple
            or any(type(item) is not FrameDecision for item in report.decisions)):
        raise UnsupportedPresentation("Kết quả preflight Word không khớp tài liệu hoặc manifest")
    ids = [item.frame_id for item in report.decisions]
    expected = {frame.frame_id for frame in artifact.manifest.frames}
    if (any(type(item.frame_id) is not str or type(item.status) is not str for item in report.decisions)
            or len(ids) != len(set(ids)) or set(ids) != expected
            or any(item.status != "verified_fit" for item in report.decisions)):
        raise UnsupportedPresentation("Minipage chưa đạt kiểm chứng vừa khung đầy đủ")
    # A malicious provider can bypass frozen dataclasses with object.__setattr__;
    # reject mutations rather than returning bytes bound to an old decision.
    after = freeze_artifact(artifact.docx_bytes, artifact.manifest)
    if (after.docx_sha256 != checked.docx_sha256 or artifact.docx_sha256 != checked.docx_sha256 or
            after.manifest.manifest_sha256 != bound_manifest_sha256):
        raise PreflightContractError("Artifact changed during preflight")
    return artifact.docx_bytes
