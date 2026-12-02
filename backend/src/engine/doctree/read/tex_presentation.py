"""Read presentation syntax without choosing a renderer's layout context.

This module retains minipage header information. It does not apply TeX defaults,
evaluate dimensions/macros, or promise that the current TreeDoc can retain every
syntactically supported option.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re


class PresentationSyntaxError(ValueError):
    """A presentation argument is malformed or outside the supported grammar."""


class UnsupportedPresentation(ValueError):
    """Valid parsed syntax cannot yet be retained by the current TreeDoc."""


@dataclass(frozen=True)
class DimensionSpec:
    raw: str
    value: float | None
    unit: str | None = None
    reference: str | None = None


@dataclass(frozen=True)
class MinipageSpec:
    # None means absent/empty syntax; optional_arguments distinguishes the two.
    # In particular, None is not a claim about LaTeX's default positioning.
    position: str | None
    height: DimensionSpec | None
    inner_position: str | None
    width: DimensionSpec
    optional_arguments: tuple[str, ...] = ()


_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
_DIMENSION = re.compile(
    rf"(?:(?P<relative>{_NUMBER})\s*)?\\(?P<reference>linewidth|textwidth)"
    rf"|(?P<absolute>{_NUMBER})\s*(?P<unit>pt|bp|cm|mm|in|em|ex|pc|dd|cc|sp)"
)


def _balanced_argument(text: str, start: int, opening: str, closing: str) -> tuple[str, int]:
    if start >= len(text) or text[start] != opening:
        raise PresentationSyntaxError(f"minipage thiếu đối số {opening}...{closing}")
    depth, braces, i = 1, 0, start + 1
    while i < len(text):
        char = text[i]
        if char == "\\":
            command = re.match(r"\\(?:[A-Za-z]+|.)", text[i:], re.S)
            i += len(command.group(0)) if command else 1
            continue
        if opening == "[":
            if char == "{":
                braces += 1
            elif char == "}":
                braces -= 1
                if braces < 0:
                    raise PresentationSyntaxError("tùy chọn minipage thừa dấu } đóng")
            elif not braces and char == opening:
                depth += 1
            elif not braces and char == closing:
                depth -= 1
        elif char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
        if depth == 0:
            return text[start + 1:i], i + 1
        i += 1
    raise PresentationSyntaxError(f"đối số minipage thiếu dấu {closing} đóng")


def _dimension(raw: str, name: str, *, allow_empty: bool = False) -> DimensionSpec:
    value = raw.strip()
    if allow_empty and not value:
        return DimensionSpec(raw, None)
    match = _DIMENSION.fullmatch(value)
    if not match:
        raise PresentationSyntaxError(f"{name} minipage chưa hỗ trợ: {raw!r}")
    number = float(match.group('absolute') or match.group('relative') or 1)
    if not math.isfinite(number):
        raise PresentationSyntaxError(f"{name} minipage phải là độ dài hữu hạn")
    if name == "chiều rộng" and number <= 0:
        raise PresentationSyntaxError("chiều rộng minipage phải lớn hơn 0")
    return DimensionSpec(raw, number, match.group('unit'), match.group('reference'))


def read_minipage_spec(text: str, start: int = 0) -> tuple[MinipageSpec, int]:
    """Read ``[position][height][inner-position]{width}`` and consumed offset.

    Empty optional arguments retain their presence and raw value. Only finite
    numeric lengths and linewidth/textwidth references are recognized; no TeX
    expression or arbitrary macro evaluation takes place.
    """
    if not isinstance(text, str) or not isinstance(start, int) or not 0 <= start <= len(text):
        raise PresentationSyntaxError("vị trí đọc minipage không hợp lệ")
    i, options = start, []
    while True:
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text) or text[i] != "[":
            break
        if len(options) == 3:
            raise PresentationSyntaxError("minipage có nhiều hơn 3 tùy chọn")
        option, i = _balanced_argument(text, i, "[", "]")
        options.append(option)
    width_raw, end = _balanced_argument(text, i, "{", "}")
    position = (options[0].strip() or None) if options else None
    if position is not None and position not in {"t", "c", "b"}:
        raise PresentationSyntaxError(f"vị trí ngoài minipage không hợp lệ: {position!r}")
    height = _dimension(options[1], "chiều cao", allow_empty=True) if len(options) >= 2 else None
    inner = (options[2].strip() or None) if len(options) >= 3 else None
    if inner is not None and inner not in {"t", "c", "b", "s"}:
        raise PresentationSyntaxError(f"vị trí trong minipage không hợp lệ: {inner!r}")
    width = _dimension(width_raw, "chiều rộng")
    return MinipageSpec(position, height, inner, width, tuple(options)), end
