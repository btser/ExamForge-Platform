"""Resolve source minipage box intent without enabling a visual renderer.

Outer positioning and inner positioning describe different TeX operations.
The former selects the reference of the box relative to surrounding content;
the latter places content inside a requested height. Neither is equivalent to
the legacy column ``valign`` approximation. Consumers must not replace their
visual capability checks with this contract.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

from .presentation import validate_column_minipage
from .read.tex_presentation import MinipageSpec, UnsupportedPresentation
from .spacing import length_spec, spacing_length_points


@dataclass(frozen=True)
class MinipageBoxIntent:
    """Immutable source semantics, not proof of HTML/Word layout support.

    ``spec`` retains declared slots and raw lengths. ``height_points`` uses
    physical points (1/72 inch), or None for natural height. ``inner_position``
    may be ``s`` (TeX's vertical stretching); representing it does not claim a
    CSS or Word equivalent exists.
    """

    spec: MinipageSpec
    outer_position: str
    inner_position: str
    height_points: float | None


def derive_minipage_box_intent(column: dict) -> MinipageBoxIntent | None:
    """Derive only explicit minipage provenance, without changing ``column``.

    The LaTeX kernel's minipage defaults are a centered outer reference and
    natural height with inner ``s``. When a height is declared but an inner
    position is omitted, the inner position inherits the outer one. An empty
    declared slot is deliberately unsupported, never treated as an omission.

    Only positive physical height literals resolve here. Font-relative and
    reference-relative lengths require an assignment context not retained by
    the current minipage metadata, so this function does not guess one.
    """
    spec = validate_column_minipage(column)
    if spec is None:
        return None

    if any(not option.strip() for option in spec.optional_arguments):
        raise UnsupportedPresentation(
            "Slot minipage rỗng chưa có ánh xạ bố cục; không thể coi là tùy chọn bị bỏ qua"
        )

    outer = spec.position if spec.position is not None else "c"
    height_points = None
    if spec.height is None:
        inner = "s"
    else:
        height = spec.height
        if height.reference or height.unit in {"em", "ex"}:
            raise UnsupportedPresentation(
                "Chiều cao minipage tương đối cần ngữ cảnh khai báo chưa được lưu"
            )
        if height.value is None or height.value <= 0:
            raise UnsupportedPresentation(
                "Chiều cao minipage cần là độ dài vật lý lớn hơn 0"
            )
        height_points = spacing_length_points(length_spec(height.raw))
        if not math.isfinite(height_points) or height_points <= 0:
            raise UnsupportedPresentation(
                "Chiều cao minipage không còn là độ dài vật lý dương hữu hạn sau quy đổi"
            )
        inner = spec.inner_position if spec.inner_position is not None else outer

    return MinipageBoxIntent(
        spec=spec,
        outer_position=outer,
        inner_position=inner,
        height_points=height_points,
    )
