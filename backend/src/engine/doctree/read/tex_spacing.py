"""Lexical spacing annotation before presentation wrappers are removed."""
from __future__ import annotations

import copy
import re

from ..font_sizes import FONT_SIZE_POINTS, font_size
from ..spacing import length_spec
from .tex_presentation import _balanced_argument, read_minipage_spec, UnsupportedPresentation

TABLE_MARKER_RE = re.compile(r"\x00TS\d+\x00")
GAP_MARKER_RE = re.compile(r"\x00SG\d+\x00")
_COMMAND = re.compile(r"\\(?:[A-Za-z]+|.)", re.S)
_SPACING_SYNTAX = re.compile(r"\\tabcolsep\b|\\\\\s*\[|@\s*\{")
_TRANSPARENT_COMMANDS = {
    'textbf', 'textit', 'underline', 'textsubscript', 'textsuperscript',
    'textcolor', 'hspace', 'vspace', 'centering', 'raggedleft', 'raggedright',
    'noindent', 'par', 'hfill', 'smallskip', 'medskip', 'bigskip', 'hline',
    'cline', 'multicolumn', 'item', 'dots',
}


def reject_external_spacing(text):
    """The question reader cannot evaluate document-wide TeX assignments yet."""
    protected = re.sub(r"\\begin\{tikzpicture\}.*?\\end\{tikzpicture\}", "", text, flags=re.S)
    protected = re.sub(r"(?<!\\)%[^\n]*", "", protected)
    outside = re.sub(r"\\begin\{ex\}.*?\\end\{ex\}", "", protected, flags=re.S)
    if re.search(r"\\(?:setlength|addtolength)\s*\{\s*\\tabcolsep\s*\}|\\tabcolsep\s*=", outside):
        raise UnsupportedPresentation("tabcolsep ngoài khối ex/preamble chưa được bảo toàn; đặt khai báo trong nhóm nội dung câu")


def reject_question_spacing(text, read_group):
    """Question-top-level assignments cannot yet flow across split fields."""
    text = re.sub(r"\\begin\{tikzpicture\}.*?\\end\{tikzpicture\}", "", text, flags=re.S)
    text = re.sub(r"\$\$.*?\$\$|\$.*?\$|\\\[.*?\\\]|\\\(.*?\\\)", "", text, flags=re.S)
    text = re.sub(r"(?<!\\)%[^\n]*", "", text)
    depth, environments, i = 0, [], 0
    while i < len(text):
        if text[i] == '\\':
            match = _COMMAND.match(text, i)
            token, end = match.group(), match.end()
            if token == r'\setlength' and not depth and not environments:
                register, _ = read_group(text, end)
                if register.strip() == r'\tabcolsep':
                    raise UnsupportedPresentation('tabcolsep ở đầu câu chưa truyền qua các trường đề/đáp án/lời giải; đặt trong nhóm hoặc môi trường nội dung')
            if token in (r'\begin', r'\end'):
                kind, end = read_group(text, end)
                if token == r'\begin': environments.append(kind)
                elif environments and environments[-1] == kind: environments.pop()
            i = end
            continue
        if text[i] == '{': depth += 1
        elif text[i] == '}': depth -= 1
        i += 1


def annotate_spacing(text, annotations, read_group):
    out, groups, environments = [], [], []
    current_size, current_sep = None, None
    i = 0

    def add_marker(prefix, value):
        key = f"\x00{prefix}{sum(k.startswith(chr(0)+prefix) for k in annotations)}\x00"
        annotations[key] = value
        return key

    while i < len(text):
        char = text[i]
        if char == "\x00":
            end = text.index("\x00", i + 1) + 1
            out.append(text[i:end]); i = end; continue
        if char == "{":
            groups.append((current_size, current_sep)); out.append(char); i += 1; continue
        if char == "}":
            if groups:
                current_size, current_sep = groups.pop()
            out.append(char); i += 1; continue
        if char == "&" and environments and environments[-1][0] == "tabular" and len(groups) == environments[-1][3]:
            _, current_size, current_sep, _ = environments[-1]
        if char != "\\":
            out.append(char); i += 1; continue
        match = _COMMAND.match(text, i)
        token, end = match.group(), match.end()
        name = token[1:]
        if name in FONT_SIZE_POINTS:
            current_size = font_size(name)
        elif token == r"\tabcolsep":
            raise UnsupportedPresentation("gán tabcolsep trực tiếp chưa hỗ trợ; dùng setlength với độ dài tường minh")
        elif token == r"\addtolength":
            register, _ = read_group(text, end)
            if register.strip() == r"\tabcolsep":
                raise UnsupportedPresentation("addtolength cho tabcolsep chưa được bảo toàn")
        elif token == r"\global" and re.match(r"\s*\\setlength\s*\{\s*\\tabcolsep\s*\}", text[end:]):
            raise UnsupportedPresentation("tabcolsep toàn cục chưa được bảo toàn")
        elif token == r"\setlength":
            register, stop = read_group(text, end)
            raw, stop = read_group(text, stop)
            if register.strip() != r"\tabcolsep":
                raise ValueError("chỉ hỗ trợ setlength{\\tabcolsep}{độ dài tường minh}")
            current_sep = length_spec(raw, current_size, nonnegative=True)
            i = stop; continue
        elif token in (r"\begin", r"\end"):
            kind, stop = read_group(text, end)
            if token == r"\begin":
                environments.append((kind, current_size, current_sep, len(groups)))
                if kind == "tabular":
                    probe = stop
                    while probe < len(text) and text[probe].isspace(): probe += 1
                    if probe < len(text) and text[probe] == '[':
                        _, stop = _balanced_argument(text, probe, '[', ']')
                    _, stop = read_group(text, stop)
                    out.append(text[i:stop])
                    out.append(add_marker("TS", {"spacing_context": {"tabcolsep": copy.deepcopy(current_sep), "font_size": copy.deepcopy(current_size)}}))
                    i = stop; continue
                if kind == "minipage":
                    _, stop = read_minipage_spec(text, stop)
            elif environments:
                if environments[-1][0] != kind:
                    raise ValueError("phạm vi môi trường khoảng cách không cân bằng")
                _, current_size, current_sep, _ = environments.pop()
            out.append(text[i:stop]); i = stop; continue
        elif token == r"\\":
            probe = end
            while probe < len(text) and text[probe] in ' \t': probe += 1
            if probe < len(text) and text[probe] == '*':
                raise UnsupportedPresentation("ngắt dòng có dấu * chưa được bảo toàn")
            if probe < len(text) and text[probe] == '[':
                raw, stop = _balanced_argument(text, probe, '[', ']')
                gap = length_spec(raw, current_size)
                out.append(token + add_marker("SG", {"spacing_after": gap}))
                if environments and environments[-1][0] == 'tabular' and len(groups) == environments[-1][3]:
                    _, current_size, current_sep, _ = environments[-1]
                i = stop; continue
            if environments and environments[-1][0] == 'tabular' and len(groups) == environments[-1][3]:
                _, current_size, current_sep, _ = environments[-1]
        elif name.isalpha() and name not in _TRANSPARENT_COMMANDS:
            probe = end
            while probe < len(text):
                while probe < len(text) and text[probe].isspace(): probe += 1
                if probe >= len(text) or text[probe] not in '[{': break
                opening = text[probe]
                raw, probe = _balanced_argument(text, probe, opening, ']' if opening == '[' else '}')
                if _SPACING_SYNTAX.search(raw):
                    raise UnsupportedPresentation(f'khoảng cách trong đối số macro chưa hỗ trợ: {token}')
        out.append(text[i:end]); i = end
    return ''.join(out)


def column_separators(spec, read_group, size=None):
    """Only empty @{} and literal hspace replacement are supported in 4A."""
    separators, i = [None], 0

    def replace_boundary(value):
        previous = separators[-1]
        if previous is not None:
            def is_zero(item):
                return float(re.match(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)', item['tex']).group()) == 0
            if not (is_zero(previous) and is_zero(value)):
                raise UnsupportedPresentation('nhiều @{...} liên tiếp tại một ranh giới cột chưa được bảo toàn')
        separators[-1] = value
    while i < len(spec):
        char = spec[i]; i += 1
        if char.isspace() or char == '|': continue
        if char in 'lcrpmb':
            if char in 'pmb': _, i = read_group(spec, i)
            separators.append(None)
        elif char == '@':
            raw, i = read_group(spec, i)
            if not raw.strip():
                value = length_spec('0pt', size)
            elif raw.strip() in (r'\quad', r'\qquad'):
                value = length_spec('1em' if raw.strip() == r'\quad' else '2em', size)
            else:
                match = re.fullmatch(r"\s*\\hspace\s*\{([^{}]+)\}\s*", raw)
                if not match: raise UnsupportedPresentation("nội dung @{...} chưa hỗ trợ; chỉ nhận @{} hoặc hspace tường minh")
                value = length_spec(match.group(1), size)
            replace_boundary(value)
        elif char == '*':
            raw_count, i = read_group(spec, i); repeated, i = read_group(spec, i)
            sub = column_separators(repeated, read_group, size)
            for _ in range(int(raw_count)):
                if sub[0] is not None: replace_boundary(copy.deepcopy(sub[0]))
                separators.extend(copy.deepcopy(sub[1:]))
        elif char in '><':
            # Existing column text-style handling is outside spacing Phase 4A.
            _, i = read_group(spec, i)
        elif char == '!':
            _, i = read_group(spec, i)
            raise UnsupportedPresentation("khoảng cách !{...} chưa được bảo toàn")
        else:
            raise ValueError(f"khai báo khoảng cách cột chưa hỗ trợ: {char}")
    return separators
