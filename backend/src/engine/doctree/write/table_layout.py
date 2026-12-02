"""Intrinsic Word table sizing, independent of native TeX/Word processes.

Text uses bundled font advances at high resolution. Math is a conservative
semantic approximation (not a TeX layout engine); explicit dimensions/manual
column widths remain authoritative. Font objects alone are cached.
"""
from functools import lru_cache
import logging
import math
from pathlib import Path
import re

from PIL import ImageFont
from ..read.tex_presentation import UnsupportedPresentation

LOG = logging.getLogger(__name__)
FONT_DIR = Path(__file__).resolve().parents[5] / "assets/fonts/document"


@lru_cache(maxsize=64)
def _font(name, points):
    filename = {"Times New Roman": "times.ttf", "Cambria Math": "CambriaMath.ttf",
                "bold": "timesbd.ttf", "italic": "timesi.ttf",
                "bolditalic": "timesbi.ttf"}.get(name, "times.ttf")
    if name not in ("Times New Roman", "Cambria Math", "bold", "italic", "bolditalic"):
        LOG.warning("Table sizing font %r is unsupported; approximating with bundled Times New Roman", name)
    path = FONT_DIR / filename
    try:
        return ImageFont.truetype(str(path), max(1, round(points * 8)))
    except OSError:
        LOG.warning("Table sizing font %s unavailable; using Pillow fallback metrics", path)
        return ImageFont.load_default(size=max(1, round(points * 8)))


def text_width(text, points=12, marks=(), font_name="Times New Roman"):
    face = ("bolditalic" if "bold" in marks and "italic" in marks else
            "bold" if "bold" in marks else "italic" if "italic" in marks else font_name)
    if "subscript" in marks or "superscript" in marks:
        points *= 0.7
    return max((_font(face, points).getlength(line) * 20 / 8
                for line in str(text).splitlines()), default=0)


_SYMBOLS = {"circ": "°", "times": "×", "cdot": "·", "alpha": "α", "beta": "β",
            "gamma": "γ", "Delta": "Δ", "pi": "π", "theta": "θ", "leq": "≤",
            "geq": "≥", "rightarrow": "→", "Rightarrow": "⇒", "infty": "∞",
            "pm": "±", "ne": "≠", "sqrt": "√"}


def math_width(tex, points=12):
    """Estimate displayed symbols, avoiding raw command-name character counts."""
    value = str(tex)
    # Fractions occupy the wider branch rather than the combined source text.
    fraction = re.compile(r"\\(?:dfrac|tfrac|frac)\{([^{}]*)\}\{([^{}]*)\}")
    extra = 0.0
    while fraction.search(value):
        match = fraction.search(value)
        extra += max(math_width(match[1], points * .85), math_width(match[2], points * .85)) + points * 5
        value = value[:match.start()] + value[match.end():]
    value = re.sub(r"\\(?:left|right|displaystyle|textstyle|mathrm|mathbf|mathit|text|operatorname)\b", "", value)
    value = re.sub(r"\\([A-Za-z]+)", lambda m: _SYMBOLS.get(m[1], "◇"), value)
    value = re.sub(r"\\[,;:! ]", " ", value)
    value = re.sub(r"[{}$]", "", value)
    value = value.replace("^", "").replace("_", "")
    return extra + text_width(value, points, font_name="Cambria Math")


def intrinsic_columns(placements, count, measure, padding=228, fixed_widths=None, cell_padding=None):
    """Single-cell minima first; spanning cells constrain only their span sum."""
    widths = [float(padding + 20)] * count
    spans = []
    for placement in placements:
        _, col, cell, _, span = placement
        wanted = measure(cell.get("content", [])) + (cell_padding(placement) if cell_padding else padding)
        if span == 1:
            widths[col] = max(widths[col], wanted)
        else:
            spans.append((col, span, wanted))
    fixed_widths = fixed_widths or {}
    for col, value in fixed_widths.items():
        widths[col] = value
    for col, span, wanted in sorted(spans, key=lambda item: item[1]):
        indices = list(range(col, min(count, col + span)))
        deficit = wanted - sum(widths[i] for i in indices)
        flexible = [i for i in indices if i not in fixed_widths]
        if deficit > 0 and flexible:
            for i in flexible:
                widths[i] += deficit / len(flexible)
    return widths


def column_overheads(placements, count, padding=228, cell_padding=None):
    """Largest single-cell padding/border budget in each grid column.

    A spanning cell constrains its whole span in ``intrinsic_columns`` rather
    than charging its complete padding once to every covered column.
    """
    result = [None] * count
    for placement in placements:
        _, column, _, _, span = placement
        if span == 1:
            value = float(cell_padding(placement) if cell_padding else padding)
            result[column] = max(result[column] or 0, value)
    return [float(padding) if value is None else value for value in result]


def allocate_column_widths(preferred, available, *, fixed_widths=None,
                           manual=None, width_fraction=1):
    """Allocate outer grid widths without silently changing source dimensions.

    Automatic l/c/r columns retain their natural unwrapped demand. Declared
    p/m/b widths are already resolved content widths plus their cell overhead.
    An impossible source layout fails explicitly; only user ratios deliberately
    distribute the host width. This policy is shared by initial and OLE reflow.
    """
    count = len(preferred)
    if not count or not math.isfinite(available) or available < count:
        raise ValueError("table has more columns than available width")
    if manual:
        if len(manual) != count or any(not math.isfinite(v) or v <= 0 for v in manual):
            raise ValueError("manual table widths must be positive finite ratios")
        if not math.isfinite(width_fraction) or not 0 < width_fraction <= 1:
            raise ValueError("table width fraction must be in (0, 1]")
        total = sum(manual)
        raw = [available * width_fraction * value / total for value in manual]
    else:
        fixed_widths = fixed_widths or {}
        raw = [float(fixed_widths.get(index, value)) for index, value in enumerate(preferred)]
        if any(not math.isfinite(value) or value <= 0 for value in raw):
            raise ValueError("table widths must be positive finite dimensions")
        if sum(raw) > available + 1e-7:
            raise UnsupportedPresentation(
                "Bảng cần %.2f pt nhưng vùng chứa chỉ có %.2f pt; "
                "không tự thu cột khai báo hoặc nội dung l/c/r" % (sum(raw) / 20, available / 20)
            )
    result = [max(1, round(value)) for value in raw]
    # Only redistribute integer rounding error, never rescale a source width.
    excess = max(0, sum(result) - int(available))
    for index in sorted(range(count), key=lambda i: result[i] - raw[i], reverse=True):
        if excess == 0:
            break
        if result[index] > 1:
            result[index] -= 1
            excess -= 1
    if excess:
        raise UnsupportedPresentation("Không đủ chiều rộng để làm tròn lưới bảng")
    return result
