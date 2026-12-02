"""Word-specific approximations for flexible source minipages.

Source metadata is never rewritten. Requested physical height is retained in
the source tree but does not become a fixed/minimum table row height in DOCX.
The HTML/PDF presentation boundary deliberately remains independent.
"""
from ..minipage_layout import derive_minipage_box_intent
from ..presentation import validate_column_minipage
from ..read.tex_presentation import UnsupportedPresentation


def guard_docx_column_presentation(column):
    """Accept the bounded flexible Word profile without changing the source."""
    spec = validate_column_minipage(column)
    if spec is None:
        return
    if spec.width.reference not in ("linewidth", "textwidth"):
        raise UnsupportedPresentation(
            "Word chưa hỗ trợ minipage có chiều rộng tuyệt đối"
        )
    # Also rejects unresolved/empty slots and nonpositive physical heights.
    intent = derive_minipage_box_intent(column)
    if intent.height_points is not None and intent.inner_position not in ("t", "c", "b"):
        raise UnsupportedPresentation(
            "Word linh hoạt chưa mô phỏng căn giãn dọc s trong minipage có chiều cao"
        )


def effective_docx_cell_valign(column):
    """Map content placement separately from the source's outer box alignment."""
    guard_docx_column_presentation(column)
    if "height" in column.get("minipage", {}):
        intent = derive_minipage_box_intent(column)
        return {"t": "top", "c": "center", "b": "bottom"}[intent.inner_position]
    return column.get("valign", "top")


def has_minipage_height(value):
    """Retain otherwise text-empty minipage solutions in normal Word export."""
    if isinstance(value, dict):
        metadata = value.get("minipage")
        return ((isinstance(metadata, dict) and "height" in metadata)
                or any(has_minipage_height(child) for child in value.values()))
    return isinstance(value, (list, tuple)) and any(has_minipage_height(child) for child in value)
