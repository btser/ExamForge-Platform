"""Versioned named text sizes, independent of renderer and installed TeX.

The exam exporters use a 12pt body. This explicit profile follows the standard
LaTeX article/report/book size12.clo table; snippets without a preamble opt into
that ExamForge profile. The original declaration remains stored in TreeDoc.
"""
from __future__ import annotations

import math
import re

FONT_SIZE_PROFILE = "examforge-article12-v1"
FONT_SIZE_POINTS = {
    "tiny": 6.0,
    "scriptsize": 8.0,
    "footnotesize": 10.0,
    "small": 11.0,
    "normalsize": 12.0,
    "large": 14.4,
    "Large": 17.28,
    "LARGE": 20.74,
    "huge": 24.88,
    "Huge": 24.88,
}


# Internal alphabetic tokens pass through the scoped TeX reader. The suffix
# encodes half-points relative to a 12pt body (4 through 16.5pt).
TABLE_POINTS = {"TableSize" + chr(65+i): 4 + i/2 for i in range(26)}
SIZE_COMMANDS = {**FONT_SIZE_POINTS, **TABLE_POINTS}


def font_size(name: str) -> dict:
    if name not in SIZE_COMMANDS:
        raise ValueError(f"Khai báo cỡ chữ chưa hỗ trợ: {name!r}")
    return {"name": name, "profile": FONT_SIZE_PROFILE}


def font_size_points(value) -> float:
    """Validate a stored declaration; never guess a missing/unknown profile."""
    if not isinstance(value, dict) or set(value) != {"name", "profile"}:
        raise ValueError("font_size phải có đúng name và profile")
    if value["profile"] != FONT_SIZE_PROFILE:
        raise ValueError("Hồ sơ cỡ chữ chưa được hỗ trợ")
    name = value["name"]
    if not isinstance(name, str) or name not in SIZE_COMMANDS:
        raise ValueError("Tên cỡ chữ chưa được hỗ trợ")
    return SIZE_COMMANDS[name]


def docx_font_size_points(points: float) -> float:
    """Word run sizes use half-points; metadata retains the exact profile value."""
    if isinstance(points, bool) or not isinstance(points, (int, float)) or not math.isfinite(points) or points <= 0:
        raise ValueError("Cỡ chữ phải là số dương hữu hạn")
    return math.floor(points * 2 + 0.5) / 2


def mathtype_sized_tex(tex: str, points: float | None) -> str:
    """Use the worker's existing explicit-point STYLE, not an image-only scale."""
    if points is None:
        return tex
    if isinstance(points, bool) or not isinstance(points, (int, float)) or not math.isfinite(points) or points <= 0:
        raise ValueError("Cỡ công thức phải là số dương hữu hạn")
    return rf"\style{{font-size:{points:g}pt}}{{{tex}}}"


def validate_source_font_profile(text: str) -> None:
    """Reject unsupported preamble sizing before the importer removes it.

    This is a finite profile, not an evaluator for arbitrary classes/macros.
    Existing math-only sizing and TikZ remain outside text presentation parsing.
    """
    masked = re.sub(r"\\begin\{tikzpicture\}.*?\\end\{tikzpicture\}", "", text, flags=re.S)
    masked = re.sub(r"(?<!\\)%[^\n]*", "", masked)
    masked = re.sub(r"\$\$.*?\$\$|\$.*?\$|\\\[.*?\\\]|\\\(.*?\\\)", "", masked, flags=re.S)
    if re.search(r"\\(?:fontsize|relsize|larger|smaller)\b", masked):
        raise ValueError("Chưa hỗ trợ khai báo cỡ chữ tùy ý; nguồn cần dùng cỡ chữ có tên đã hỗ trợ")
    names = "|".join(FONT_SIZE_POINTS)
    if not re.search(rf"\\(?:{names})\b", masked):
        return
    if re.search(rf"\\(?:re)?newcommand\*?\s*\{{?\\(?:{names})\b|\\def\s*\\(?:{names})\b", masked):
        raise ValueError("Chưa hỗ trợ định nghĩa lại khai báo cỡ chữ trong nguồn")
    document = re.search(r"\\documentclass\s*(?:\[([^]]*)\])?\s*\{([^}]*)\}", masked)
    if document:
        options = {part.strip() for part in (document.group(1) or "").split(",")}
        if document.group(2).strip() not in {"article", "report", "book"} or "12pt" not in options or options & {"10pt", "11pt"}:
            raise ValueError("Cỡ chữ nguồn cần lớp article/report/book 12pt hoặc mẫu câu hỏi không có preamble")
