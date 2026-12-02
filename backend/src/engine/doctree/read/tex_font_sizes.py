"""Scoped named-size annotation after math/figures have become placeholders.

The existing block reader still owns structure. Header arguments stay opaque;
only text runs and protected math entries receive size annotations. No layout
dimensions or arbitrary macros are evaluated here.
"""
from __future__ import annotations
import re

from ..font_sizes import FONT_SIZE_POINTS, font_size
from .tex_presentation import _balanced_argument, read_minipage_spec


class FontScopeError(ValueError):
    pass


FONT_MARKER_RE = re.compile(r"\x00FS([A-Za-z]+|_)\x00")
_COMMAND = re.compile(r"\\(?:[A-Za-z]+|.)", re.S)
_PLACEHOLDER = re.compile(r"\x00(?:M\d+|FIG[^\x00]+|TS\d+|SG\d+)\x00")


def annotate_font_sizes(text, maths, read_group, initial_size=None):
    if initial_size is None and not any(m.group(0)[1:] in FONT_SIZE_POINTS for m in _COMMAND.finditer(text)):
        return text
    out, groups, environments = [], [], []
    current, i = initial_size, 0

    def marker():
        return "\x00FS" + (current or "_") + "\x00"

    def optional(end):
        start = end
        while start < len(text) and text[start].isspace():
            start += 1
        if start < len(text) and text[start] == "[":
            raw, stop = _balanced_argument(text, start, "[", "]")
            if any(m.group(0)[1:] in FONT_SIZE_POINTS for m in _COMMAND.finditer(raw)):
                raise FontScopeError("cỡ chữ trong tùy chọn cấu trúc chưa hỗ trợ")
            return stop
        return end

    while i < len(text):
        if text[i] == "\x00":
            match = _PLACEHOLDER.match(text, i)
            if not match:
                raise FontScopeError("placeholder trong phạm vi cỡ chữ không hợp lệ")
            key = match.group(0)
            if key in maths and current is not None:
                maths[key]["font_size"] = font_size(current)
            out.append(key)
            i = match.end()
            continue
        if text[i] == "\\":
            match = _COMMAND.match(text, i)
            token, end = match.group(0), match.end()
            name = token[1:]
            if name in FONT_SIZE_POINTS:
                current = name
                while end < len(text) and text[end] in " \t":
                    end += 1
                i = end
                continue
            if token in (r"\begin", r"\end"):
                kind, end = read_group(text, end)
                if token == r"\begin":
                    if kind == "minipage":
                        _spec, end = read_minipage_spec(text, end)
                    elif kind == "tabular":
                        end = optional(end)
                        _spec, end = read_group(text, end)
                    elif kind in ("itemize", "enumerate", "description", "table"):
                        end = optional(end)
                    elif kind in ("multicols", "multicols*"):
                        _count, end = read_group(text, end)
                    environments.append((kind, current, len(groups)))
                else:
                    if not environments or environments[-1][0] != kind or environments[-1][2] != len(groups):
                        raise FontScopeError("phạm vi môi trường/cỡ chữ không cân bằng")
                    _kind, current, _depth = environments.pop()
                out.append(text[i:end])
                i = end
                continue
            if token == r"\\":
                # Optional row spacing belongs to syntax, not to a sized text run.
                spacing = re.match(r"[ \t]*\*?[ \t]*", text[end:])
                end += spacing.end()
                if end < len(text) and text[end] == '[':
                    _skip, end = _balanced_argument(text, end, '[', ']')
                if environments and environments[-1][0] == "tabular" and len(groups) == environments[-1][2]:
                    current = environments[-1][1]
            elif token in (r"\item", r"\multicolumn"):
                if token == r"\item":
                    start = end
                    while start < len(text) and text[start].isspace():
                        start += 1
                    if start < len(text) and text[start] == '[':
                        label, end = _balanced_argument(text, start, '[', ']')
                        label = annotate_font_sizes(label, maths, read_group, initial_size=current)
                        out.append(text[i:start + 1] + label + ']')
                        i = end
                        continue
                else:
                    _span, end = read_group(text, end)
                    _spec, end = read_group(text, end)
            elif token == r"\cline":
                _range, end = read_group(text, end)
            elif token == r"\captionsetup":
                # Options are structural syntax. The block reader validates
                # their bounded position and supported values later.
                _options, end = read_group(text, end)
            elif token == r"\captionof":
                # Only the type is opaque; traverse the caption's following
                # group normally so inherited/nested text sizes are retained.
                probe = end
                while probe < len(text) and text[probe].isspace():
                    probe += 1
                if probe < len(text) and text[probe] == "*":
                    probe += 1
                _kind, end = read_group(text, probe)
            elif not name.isalpha():
                out.append(marker())
            elif name not in {"textbf", "textit", "underline", "textsubscript", "textsuperscript", "centering", "raggedleft", "raggedright", "par", "hfill", "smallskip", "medskip", "bigskip", "hline"}:
                # Inspect opaque macro arguments before interpreting any nested
                # declaration: an unknown macro may discard/reorder its input.
                probe = end
                while probe < len(text):
                    while probe < len(text) and text[probe].isspace():
                        probe += 1
                    if probe < len(text) and text[probe] in '[{':
                        opening = text[probe]
                        raw, probe = _balanced_argument(text, probe, opening, ']' if opening == '[' else '}')
                        if any(m.group(0)[1:] in FONT_SIZE_POINTS for m in _COMMAND.finditer(raw)):
                            raise FontScopeError(f"cỡ chữ trong đối số lệnh chưa hỗ trợ: {token}")
                    else:
                        break
                if current is not None:
                    raise FontScopeError(f"lệnh trong phạm vi cỡ chữ chưa hỗ trợ: {token}")
            out.append(text[i:end])
            i = end
            continue
        char = text[i]
        if char == "{":
            groups.append(current)
            out.append(char)
            i += 1
            continue
        if char == "}":
            if not groups:
                raise FontScopeError("phạm vi cỡ chữ thừa dấu } đóng")
            current = groups.pop()
            out.append(char)
            i += 1
            continue
        if char == "&" and environments and environments[-1][0] == "tabular" and len(groups) == environments[-1][2]:
            current = environments[-1][1]
            out.append(char)
            i += 1
            continue
        end = i + 1
        while end < len(text) and text[end] not in "\\{}&\x00":
            end += 1
        raw = text[i:end]
        # The block reader starts a fresh inline state for each paragraph.
        # Repeat the lexical size after paragraph separators, rather than
        # leaving its only marker attached to the preceding paragraph.
        for part in re.split(r"(\n[ \t]*\n)", raw):
            out.append((marker() if part.strip() else "") + part)
        i = end
    if groups or environments:
        raise FontScopeError("phạm vi cỡ chữ chưa đóng")
    return "".join(out)
