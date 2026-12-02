"""Experimental source-to-OOXML frames; never a production height capability.

The explicit builder creates a candidate only. It does not release files or run
Word. Markers prove structural correspondence, not native geometry or glyphs.
Lifecycle stamps describe trusted orchestration, not signed attestations.
"""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import asdict
import io
import json
import zipfile

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE
from docx.enum.text import WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, Twips
from lxml import etree

from ..minipage_layout import derive_minipage_box_intent
from ..read.tex_presentation import UnsupportedPresentation
from .docx_fonts import embed_document_fonts
from .docx_math import finalize_math_document
from .docx_preflight_contract import (
    PreflightContractError, _canonical, _validate_docx, _validate_manifest,
    collect_frame_manifest, freeze_artifact,
)

PREFIX = "ExamForge.Minipage:"
COLUMN_PREFIX = "ExamForge.MinipageColumns:"
_VAR_PREFIX = "ExamForge.Minipage."
_ACTIVE = ContextVar("experimental_word_minipage_frames", default=None)
_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


def is_exact_qa_active():
    """Explicit fixed-frame QA must not inherit flexible image resizing."""
    return _ACTIVE.get() is not None


def _set(parent, tag, **attributes):
    element = OxmlElement("w:" + tag)
    for key, value in attributes.items():
        element.set(qn("w:" + key), str(value))
    successors = {
        "tblBorders": ("w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook", "w:tblCaption", "w:tblDescription", "w:tblPrChange"),
        "tblCellMar": ("w:tblLook", "w:tblCaption", "w:tblDescription", "w:tblPrChange"),
        "cantSplit": ("w:trHeight", "w:tblHeader", "w:tblCellSpacing", "w:jc", "w:hidden", "w:ins", "w:del", "w:trPrChange"),
        "docVars": ("w:rsids", "m:mathPr", "w:attachedSchema", "w:themeFontLang", "w:clrSchemeMapping", "w:doNotIncludeSubdocsInStats", "w:doNotAutoCompressPictures", "w:forceUpgrade", "w:captions", "w:readModeInkLockDown", "w:smartTagType", "w:schemaLibrary", "w:shapeDefaults", "w:doNotEmbedSmartTags", "w:decimalSymbol", "w:listSeparator"),
    }
    if tag in successors:
        tags = {qn(name) for name in successors[tag]}
        following = next((child for child in parent if child.tag in tags), None)
        if following is not None:
            parent.insert(list(parent).index(following), element)
        else:
            parent.append(element)
    else:
        parent.append(element)
    return element


def _ancestors(frame, manifest):
    return [other.frame_id for other in manifest.frames
            if frame.source_path.startswith(other.source_path + "/content/")]


def _description(frame, manifest):
    return _canonical({"version": 1, "source_sha256": manifest.source_sha256,
                       "manifest_sha256": manifest.manifest_sha256,
                       "frame": asdict(frame),
                       "ancestor_frames": _ancestors(frame, manifest)}).decode("utf-8")


def _group_path(frame):
    return frame.source_path.rsplit("/columns/", 1)[0]


def _group_description(frame, manifest):
    return _canonical({"version": 1, "source_sha256": manifest.source_sha256,
                       "manifest_sha256": manifest.manifest_sha256,
                       "source_path": _group_path(frame),
                       "column_count": frame.group_column_count}).decode("utf-8")


def _wrapper(paragraph):
    fmt = paragraph.paragraph_format
    fmt.space_before = fmt.space_after = Pt(0)
    fmt.line_spacing = Twips(1)
    fmt.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    mark = _set(paragraph._p.get_or_add_pPr(), "rPr")
    _set(mark, "sz", val=2)
    _set(mark, "szCs", val=2)


def _zero_table(table):
    table.autofit = False
    for tag in ("tblBorders", "tblCellMar"):
        for child in list(table._tbl.tblPr.findall(qn("w:" + tag))):
            table._tbl.tblPr.remove(child)
    borders = _set(table._tbl.tblPr, "tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        _set(borders, edge, val="nil")
    margins = _set(table._tbl.tblPr, "tblCellMar")
    for edge in ("top", "left", "bottom", "right"):
        _set(margins, edge, w=0, type="dxa")


def try_write_height_columns(host, node, figures, math_batch):
    """Scoped writer hook; default calls return False without changing anything."""
    active = _ACTIVE.get()
    if active is None:
        return False
    manifest, by_object = active
    columns = node.get("columns", [])
    if not any(id(column) in by_object for column in columns):
        return False
    from .docx import _write_columns

    intents = [derive_minipage_box_intent(column) for column in columns]
    if any(intent is None or intent.outer_position != "c" or
           intent.spec.width.reference not in ("linewidth", "textwidth")
           for intent in intents):
        raise UnsupportedPresentation("Khối minipage thử nghiệm cần mọi cột có nguồn outer c và rộng tương đối")
    removed = []
    try:
        # These are private snapshots, never the caller's source dictionaries.
        for column in columns:
            metadata = column["minipage"]
            removed.append({key: metadata.pop(key) for key in ("height", "inner_position") if key in metadata})
        outer = _write_columns(host, node, figures, math_batch)
    finally:
        for column, fields in zip(columns, removed):
            column["minipage"].update(fields)
    _zero_table(outer)
    representative = next(by_object[id(column)] for column in columns if id(column) in by_object)
    _set(outer._tbl.tblPr, "tblCaption", val=COLUMN_PREFIX + _group_path(representative))
    _set(outer._tbl.tblPr, "tblDescription", val=_group_description(representative, manifest))
    _set(outer.rows[0]._tr.get_or_add_trPr(), "cantSplit")
    for cell, column in zip(outer.rows[0].cells, columns):
        frame = by_object.get(id(column))
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        if frame is None:
            continue
        target = round(frame.target_height_pt * 20)
        if target < 1:
            raise UnsupportedPresentation("Chiều cao minipage nhỏ hơn một twip chưa được hỗ trợ")
        nodes = [child for child in cell._tc if child.tag != qn("w:tcPr")]
        table = cell.add_table(rows=1, cols=1)
        _zero_table(table)
        _set(table._tbl.tblPr, "tblCaption", val=PREFIX + frame.frame_id)
        _set(table._tbl.tblPr, "tblDescription", val=_description(frame, manifest))
        table.columns[0].width = cell.width
        table.cell(0, 0).width = cell.width
        table.rows[0].height = Twips(target)
        table.rows[0].height_rule = WD_ROW_HEIGHT_RULE.EXACTLY
        _set(table.rows[0]._tr.get_or_add_trPr(), "cantSplit")
        inner = table.cell(0, 0)
        inner.vertical_alignment = (WD_CELL_VERTICAL_ALIGNMENT.TOP if frame.inner_position == "t"
                                    else WD_CELL_VERTICAL_ALIGNMENT.CENTER)
        for child in list(inner._tc):
            if child.tag != qn("w:tcPr"):
                inner._tc.remove(child)
        for child in nodes:
            inner._tc.append(child)
        _wrapper(cell.paragraphs[-1])
        leading = cell.add_paragraph()
        _wrapper(leading)
        table._tbl.addprevious(leading._p)
    return True


def _part(data, name):
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        return etree.fromstring(package.read(name), etree.XMLParser(resolve_entities=False, no_network=True))


def validate_frame_mapping(data, manifest, *, require_finalized=True):
    """Check marked frame bijection, shape, source context and lifecycle stamp.

    Unmarked ordinary tables are not inferred to be minipages. This is not an
    independent reconstruction of source semantics from arbitrary Word files.
    """
    _validate_docx(data)
    _validate_manifest(manifest)
    root = _part(data, "word/document.xml")
    marked = []
    groups = []
    for table in root.findall(".//w:tbl", _NS):
        captions = table.findall("w:tblPr/w:tblCaption", _NS)
        values = [caption.get(qn("w:val"), "") for caption in captions]
        descriptions = table.findall("w:tblPr/w:tblDescription", _NS)
        described_group = any('"manifest_sha256"' in item.get(qn("w:val"), "") and
                              '"column_count"' in item.get(qn("w:val"), "") for item in descriptions)
        if any(value.startswith(COLUMN_PREFIX) for value in values) or described_group:
            if len(captions) != 1 or len(descriptions) != 1:
                raise PreflightContractError("Malformed minipage column group marker")
            if not values[0].startswith(COLUMN_PREFIX):
                raise PreflightContractError("Minipage column group lost its caption")
            groups.append((values[0][len(COLUMN_PREFIX):], table, descriptions[0]))
            continue
        # Also catch descriptions left behind after a converter removes captions.
        reserved = any(value.startswith(PREFIX) for value in values)
        described = any('"manifest_sha256"' in item.get(qn("w:val"), "") and
                        '"ancestor_frames"' in item.get(qn("w:val"), "") for item in descriptions)
        if not reserved and not described:
            continue
        if len(captions) != 1 or len(descriptions) != 1 or not values[0].startswith(PREFIX):
            raise PreflightContractError("Malformed minipage frame markers")
        marked.append((values[0][len(PREFIX):], table, descriptions[0]))
    if [item[0] for item in marked] != [frame.frame_id for frame in manifest.frames]:
        raise PreflightContractError("Missing, extra, duplicate or reordered minipage frame")
    expected_groups = list(dict.fromkeys(_group_path(frame) for frame in manifest.frames))
    if [item[0] for item in groups] != expected_groups:
        raise PreflightContractError("Missing, extra or reordered minipage column group")
    for path, group, description in groups:
        frame = next(frame for frame in manifest.frames if _group_path(frame) == path)
        if description.get(qn("w:val")) != _group_description(frame, manifest):
            raise PreflightContractError("Minipage column group differs from source")
        if (len(group.findall("w:tr", _NS)) != 1 or
                len(group.findall("w:tr/w:tc", _NS)) != frame.group_column_count):
            raise PreflightContractError("Minipage column group shape changed")
        group_row = group.find("w:tr", _NS)
        group_keep = group_row.findall("w:trPr/w:cantSplit", _NS)
        if (group_row.findall("w:trPr/w:trHeight", _NS) or len(group_keep) != 1 or
                group_keep[0].get(qn("w:val"), "true") not in ("1", "true", "on")):
            raise PreflightContractError("Minipage column group must retain natural unsplit height")
        if (group.findall("w:tr/w:tc/w:tcPr/w:gridSpan", _NS) or
                group.findall("w:tr/w:tc/w:tcPr/w:vMerge", _NS)):
            raise PreflightContractError("Merged minipage column containers are not supported")
    for (frame_id, table, description), frame in zip(marked, manifest.frames):
        if description.get(qn("w:val")) != _description(frame, manifest):
            raise PreflightContractError("Minipage source mapping differs from manifest")
        rows = table.findall("w:tr", _NS)
        cells = table.findall("w:tr/w:tc", _NS)
        if len(rows) != 1 or len(cells) != 1:
            raise PreflightContractError("Minipage frame must be a single row/cell")
        if (cells[0].findall("w:tcPr/w:gridSpan", _NS) or
                cells[0].findall("w:tcPr/w:vMerge", _NS)):
            raise PreflightContractError("Merged minipage frame cells are not supported")
        heights = rows[0].findall("w:trPr/w:trHeight", _NS)
        keep = rows[0].findall("w:trPr/w:cantSplit", _NS)
        alignment = cells[0].findall("w:tcPr/w:vAlign", _NS)
        if (len(heights) != 1 or heights[0].get(qn("w:hRule")) != "exact" or
                heights[0].get(qn("w:val")) != str(round(frame.target_height_pt * 20)) or
                len(keep) != 1 or keep[0].get(qn("w:val"), "true") not in ("1", "true", "on") or
                len(alignment) != 1 or alignment[0].get(qn("w:val")) !=
                ("top" if frame.inner_position == "t" else "center")):
            raise PreflightContractError("Minipage frame height or inner alignment changed")
        ancestors = []
        for ancestor in reversed(list(table.iterancestors(qn("w:tbl")))):
            caption = ancestor.find("w:tblPr/w:tblCaption", _NS)
            if caption is not None and caption.get(qn("w:val"), "").startswith(PREFIX):
                ancestors.append(caption.get(qn("w:val"))[len(PREFIX):])
        if ancestors != _ancestors(frame, manifest):
            raise PreflightContractError("Minipage frame moved outside its source ancestor")
        parent_cell = table.getparent()
        if parent_cell is None or parent_cell.tag != qn("w:tc"):
            raise PreflightContractError("Minipage frame lost its column container")
        parent_row = parent_cell.getparent()
        parent_table = parent_row.getparent() if parent_row is not None else None
        caption = parent_table.find("w:tblPr/w:tblCaption", _NS) if parent_table is not None else None
        if (parent_row is None or parent_table is None or parent_row.tag != qn("w:tr") or parent_table.tag != qn("w:tbl") or
                caption is None or caption.get(qn("w:val")) != COLUMN_PREFIX + _group_path(frame) or
                parent_row.findall("w:tc", _NS).index(parent_cell) != int(frame.source_path.rsplit("/", 1)[-1])):
            raise PreflightContractError("Minipage frame moved outside its source column")
        outer_alignment = parent_cell.findall("w:tcPr/w:vAlign", _NS)
        if len(outer_alignment) != 1 or outer_alignment[0].get(qn("w:val")) != "center":
            raise PreflightContractError("Minipage outer alignment changed")
    if not manifest.frames:
        try:
            settings = _part(data, "word/settings.xml")
        except KeyError:
            settings = None
        if settings is not None and any(item.get(qn("w:name"), "").startswith(_VAR_PREFIX)
                                        for item in settings.findall("w:docVars/w:docVar", _NS)):
            raise PreflightContractError("Empty manifest has reserved minipage lifecycle stamps")
    elif require_finalized:
        try:
            settings = _part(data, "word/settings.xml")
        except (KeyError, etree.XMLSyntaxError) as exc:
            raise PreflightContractError("Missing minipage lifecycle settings") from exc
        expected = {"SourceSHA256": manifest.source_sha256,
                    "ManifestSHA256": manifest.manifest_sha256, "Lifecycle": "finalized-v1"}
        values = {}
        for item in settings.findall("w:docVars/w:docVar", _NS):
            name = item.get(qn("w:name"), "")
            if name.startswith(_VAR_PREFIX):
                if name in values:
                    raise PreflightContractError("Duplicate minipage lifecycle stamp")
                values[name] = item.get(qn("w:val"))
        if values != {_VAR_PREFIX + key: value for key, value in expected.items()}:
            raise PreflightContractError("Minipage lifecycle is not finalized for this source")


def _seal(data, manifest):
    settings = _part(data, "word/settings.xml")
    variables = settings.find("w:docVars", _NS)
    if variables is None:
        variables = _set(settings, "docVars")
    if any(item.get(qn("w:name"), "").startswith(_VAR_PREFIX) for item in variables):
        raise PreflightContractError("Refusing pre-existing lifecycle stamps")
    for name, value in {"SourceSHA256": manifest.source_sha256,
                        "ManifestSHA256": manifest.manifest_sha256,
                        "Lifecycle": "finalized-v1"}.items():
        _set(variables, "docVar", name=_VAR_PREFIX + name, val=value)
    result = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(result, "w") as target:
        target.comment = source.comment
        for info in source.infolist():
            target.writestr(info, etree.tostring(settings, xml_declaration=True, encoding="UTF-8", standalone=True)
                            if info.filename == "word/settings.xml" else source.read(info.filename))
    return result.getvalue()


def build_candidate(trees, figures, equation_format="omml"):
    """Build a frozen experimental candidate; native preflight still required.

    Finalize includes formula replacement and table reflow. Font embedding is
    then called exactly once. Both must preserve the source-to-frame mapping.
    This never writes a file or calls release_artifact. MathType selection may
    invoke its configured worker; callers must opt in and tests mock this pass.
    """
    from .docx import add_blocks, setup_document
    if equation_format not in ("omml", "mathtype"):
        raise ValueError("Unsupported equation format")
    if _ACTIVE.get() is not None:
        raise PreflightContractError("Nested candidate builders are not supported")
    # JSON value semantics: repeated references represent distinct occurrences,
    # not one mutable column rendered under two source paths.
    snapshot = json.loads(_canonical(trees))
    manifest = collect_frame_manifest(snapshot)
    by_path = {frame.source_path: frame for frame in manifest.frames}
    by_object = {}

    def index(value, path):
        if path in by_path:
            by_object[id(value)] = by_path[path]
        if isinstance(value, dict):
            for key, child in value.items():
                index(child, f"{path}/{key}")
        elif isinstance(value, list):
            for number, child in enumerate(value):
                index(child, f"{path}/{number}")

    for number, tree in enumerate(snapshot):
        index(tree, f"/{number}")
    document = setup_document(Document())
    batch = []
    token = _ACTIVE.set((manifest, by_object))
    try:
        for tree in snapshot:
            add_blocks(document, tree["content"], figures, batch)
    finally:
        _ACTIVE.reset(token)
    raw = io.BytesIO()
    document.save(raw)
    validate_frame_mapping(raw.getvalue(), manifest, require_finalized=False)
    converted = finalize_math_document(document, batch, equation_format=equation_format)
    validate_frame_mapping(converted, manifest, require_finalized=False)
    embedded = embed_document_fonts(converted)
    validate_frame_mapping(embedded, manifest, require_finalized=False)
    final = _seal(embedded, manifest) if manifest.frames else embedded
    return freeze_artifact(final, manifest)
