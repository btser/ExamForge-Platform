"""Minipage metadata validation and the current visual export boundary."""
from __future__ import annotations

import math

from .read.tex_presentation import (
    PresentationSyntaxError, UnsupportedPresentation, MinipageSpec, read_minipage_spec,
)


_MINIPAGE_FIELDS = {"width", "position", "height", "inner_position"}


def serialize_minipage_header(metadata: dict, ratio=None) -> str:
    validate_minipage_metadata(metadata, ratio)
    return _header(metadata)


def _header(metadata):
    return "".join("[" + metadata[key] + "]" for key in ("position", "height", "inner_position") if key in metadata) + "{" + metadata["width"] + "}"


def validate_minipage_metadata(metadata, ratio=None) -> MinipageSpec:
    if not isinstance(metadata, dict) or "width" not in metadata:
        raise PresentationSyntaxError("minipage phải là object có width")
    if set(metadata) - _MINIPAGE_FIELDS:
        raise PresentationSyntaxError("minipage có trường không được hỗ trợ")
    if any(not isinstance(value, str) for value in metadata.values()):
        raise PresentationSyntaxError("các thuộc tính minipage phải là chuỗi")
    if "height" in metadata and "position" not in metadata:
        raise PresentationSyntaxError("minipage.height yêu cầu position, kể cả chuỗi rỗng")
    if "inner_position" in metadata and not {"height", "position"} <= set(metadata):
        raise PresentationSyntaxError("minipage.inner_position yêu cầu position và height")
    header = _header(metadata)
    spec, end = read_minipage_spec(header)
    if end != len(header):
        raise PresentationSyntaxError("minipage chứa cú pháp ngoài header")
    declared_options = tuple(metadata[key] for key in ("position", "height", "inner_position") if key in metadata)
    if spec.optional_arguments != declared_options or spec.width.raw != metadata['width']:
        raise PresentationSyntaxError("các slot minipage không khớp metadata khai báo")
    if ratio is not None and spec.width.reference:
        if (not isinstance(ratio, (int, float)) or isinstance(ratio, bool)
                or not math.isfinite(ratio) or not math.isclose(spec.width.value, ratio, rel_tol=1e-9, abs_tol=1e-9)):
            raise PresentationSyntaxError("minipage.width không khớp tỷ lệ width của cột")
    return spec


def guard_column_presentation(column):
    """Fail explicitly before visual export; raw metadata still round-trips to TeX."""
    if "minipage" not in column:
        return
    metadata = column["minipage"]
    spec = validate_column_minipage(column)
    if "height" in metadata or "inner_position" in metadata:
        raise UnsupportedPresentation("minipage height/inner_position đã được lưu nhưng xuất HTML/DOCX chưa hỗ trợ")
    if "position" in metadata and spec.position is None:
        raise UnsupportedPresentation("minipage position=[] đã được lưu nhưng xuất HTML/DOCX chưa hỗ trợ")
    if not spec.width.reference:
        raise UnsupportedPresentation("minipage width tuyệt đối chưa có bộ giải ngữ cảnh HTML/DOCX")


def validate_column_minipage(column):
    if 'minipage' not in column:
        return None
    spec = validate_minipage_metadata(column['minipage'], column.get('width'))
    expected = {'t': 'top', 'c': 'center', 'b': 'bottom'}.get(spec.position, 'top')
    if column.get('valign', 'top') != expected:
        raise PresentationSyntaxError('minipage.position không khớp valign của cột')
    return spec
