"""Symbolic TeX spacing and normalized horizontal/vertical presentation.

Lengths resolve to physical points (1/72 inch), not TeX points. Nonzero ex
requires font metrics not retained by this contract and is never guessed.
"""
from __future__ import annotations

import copy
import math
import re

from .font_sizes import font_size, font_size_points
from .read.tex_presentation import UnsupportedPresentation

_LENGTH = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)\s*(?:pt|bp|cm|mm|in|em|ex|pc|dd|cc|sp)")
_LENGTH_PARTS = re.compile(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(pt|bp|cm|mm|in|em|ex|pc|dd|cc|sp)")
_TEX_POINT = 72 / 72.27
_PHYSICAL_POINTS = {
    "pt": _TEX_POINT, "bp": 1, "cm": 72 / 2.54, "mm": 72 / 25.4,
    "in": 72, "pc": 12 * _TEX_POINT, "dd": (1238 / 1157) * _TEX_POINT,
    "cc": 12 * (1238 / 1157) * _TEX_POINT, "sp": _TEX_POINT / 65536,
}


def length_spec(raw, size=None, *, nonnegative=False):
    value = {"tex": raw.strip(), "font_size": copy.deepcopy(size or font_size("normalsize"))}
    validate_length(value, nonnegative=nonnegative)
    return value


def validate_length(value, *, nonnegative=False):
    if not isinstance(value, dict) or set(value) != {"tex", "font_size"}:
        raise ValueError("độ dài khoảng cách phải có đúng tex và font_size")
    raw = value["tex"]
    if not isinstance(raw, str) or not _LENGTH.fullmatch(raw):
        raise ValueError("khoảng cách cần là độ dài TeX tường minh")
    number = float(re.match(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", raw).group())
    if not math.isfinite(number) or (nonnegative and number < 0):
        raise ValueError("khoảng cách phải hữu hạn và tabcolsep không được âm")
    font_size_points(value["font_size"])


def validate_cell_spacing(value):
    if not isinstance(value, dict) or not value or set(value) - {"left", "right"}:
        raise ValueError("tex_spacing của ô chỉ có left/right")
    for length in value.values():
        validate_length(length)


def validate_table_spacing(value, columns, rows):
    if not isinstance(value, dict) or set(value) != {"tabcolsep", "column_separators", "row_gaps"}:
        raise ValueError("tex_spacing của bảng cần tabcolsep, column_separators và row_gaps")
    validate_length(value["tabcolsep"], nonnegative=True)
    for name, count in (("column_separators", columns + 1), ("row_gaps", rows)):
        items = value[name]
        if not isinstance(items, list) or len(items) != count:
            raise ValueError(f"{name} phải có đúng {count} phần tử")
        for item in items:
            if item is not None:
                validate_length(item)


def guard_spacing(node):
    """Validate spacing and reject vertical values without a safe mapping."""
    if "spacing_after" in node:
        if node.get("type") != "hard_break":
            raise ValueError("spacing_after chỉ được phép trên hard_break")
        vertical_spacing_points(node["spacing_after"])
    if "tex_spacing" in node and node.get("type") not in (None, "table"):
        raise ValueError("tex_spacing chỉ được phép trên bảng hoặc ô bảng")


def spacing_length_points(value):
    """Resolve a retained literal using its assignment-time size snapshot."""
    validate_length(value)
    match = _LENGTH_PARTS.fullmatch(value["tex"])
    number, unit = float(match.group(1)), match.group(2)
    if number == 0:
        return 0.0
    if unit == "ex":
        raise UnsupportedPresentation("Khoảng cách ex cần ngữ cảnh/font metrics chưa được lưu; không thể đoán khi xuất")
    factor = font_size_points(value["font_size"]) if unit == "em" else _PHYSICAL_POINTS[unit]
    points = number * factor
    if not math.isfinite(points):
        raise ValueError("khoảng cách vượt giới hạn số đo hữu hạn")
    return points


def vertical_spacing_points(value):
    """Supported extra boundary space, with the retained font-size snapshot.

    Negative glue would require overlapping lines/rows in Word. Nonzero ex
    still needs font metrics absent from the current presentation contract.
    Neither value is silently clamped or replaced by an em heuristic.
    """
    points = spacing_length_points(value)
    if points < 0:
        raise UnsupportedPresentation("Khoảng cách dọc âm chưa thể bảo toàn an toàn khi xuất Word/PDF")
    return points


def table_row_gaps(node):
    """Extra row-bottom padding under the normalized ExamForge table model.

    This is intentionally additive padding, not a TeX strut-depth evaluator.
    A rowspan crossing a spaced boundary cannot represent that boundary with
    cell-bottom padding and therefore fails explicitly.
    """
    rows = node.get("rows", [])
    if "tex_spacing" not in node:
        return [0.0] * len(rows)
    spacing = node["tex_spacing"]
    if not isinstance(spacing, dict) or "row_gaps" not in spacing:
        raise ValueError("tex_spacing của bảng cần row_gaps")
    retained = spacing["row_gaps"]
    if not isinstance(retained, list) or len(retained) != len(rows):
        raise ValueError("row_gaps phải có đúng số hàng bảng")
    gaps = [0.0 if value is None else vertical_spacing_points(value) for value in retained]
    for start, row in enumerate(rows):
        for cell in row:
            end = start + int(cell.get("rowspan", 1)) - 1
            if any(gaps[boundary] > 0 for boundary in range(start, min(end, len(rows)))):
                raise UnsupportedPresentation("Khoảng cách sau hàng nằm bên trong ô rowspan chưa thể bảo toàn bằng padding")
    return gaps


def table_horizontal_padding(node):
    """Return physical-point padding by (row, starting column), or legacy None.

    A preamble @ replacement belongs to the preceding column's right side;
    the following column has no left tabcolsep. Multicolumn rebuilds its own
    column template: start from tabcolsep on both sides, then apply its own
    explicit edge replacements. It does not rewrite its neighbour's padding.
    """
    placements, occupied, columns = [], set(), 0
    for row_index, row in enumerate(node["rows"]):
        column = 0
        for cell in row:
            while (row_index, column) in occupied:
                column += 1
            span, height = int(cell.get("colspan", 1)), int(cell.get("rowspan", 1))
            placements.append((row_index, column, cell, span))
            occupied.update((y, x) for y in range(row_index, row_index + height)
                            for x in range(column, column + span))
            columns = max(columns, column + span)
            column += span
    active = "tex_spacing" in node or any("tex_spacing" in cell for _, _, cell, _ in placements)
    if not active:
        return None
    if "tex_spacing" in node:
        spacing = node["tex_spacing"]
        validate_table_spacing(spacing, columns, len(node["rows"]))
        table_row_gaps(node)
        separator = spacing_length_points(spacing["tabcolsep"])
        boundaries = [None if value is None else spacing_length_points(value)
                      for value in spacing["column_separators"]]
    else:
        separator = spacing_length_points(length_spec("6pt"))
        boundaries = [None] * (columns + 1)
    result = {}
    for row_index, column, cell, span in placements:
        # Cell alignment is serialized as multicolumn by the TeX writer too.
        multicolumn = span > 1 or "align" in cell or "tex_spacing" in cell
        left = separator if boundaries[column] is None else (boundaries[column] if column == 0 else 0)
        right = separator if boundaries[column + span] is None else boundaries[column + span]
        if multicolumn:
            left = right = separator
        if "tex_spacing" in cell:
            validate_cell_spacing(cell["tex_spacing"])
            if "left" in cell["tex_spacing"]:
                left = spacing_length_points(cell["tex_spacing"]["left"])
            if "right" in cell["tex_spacing"]:
                right = spacing_length_points(cell["tex_spacing"]["right"])
        if left < 0 or right < 0:
            raise UnsupportedPresentation("Khoảng đệm ngang âm chưa thể áp dụng an toàn khi xuất Word/PDF")
        result[(row_index, column)] = (left, right)
    return result


def separator_tex(value):
    if value is None:
        return ""
    validate_length(value)
    return "@{}" if float(re.match(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", value["tex"]).group()) == 0 else rf"@{{\hspace{{{value['tex']}}}}}"
