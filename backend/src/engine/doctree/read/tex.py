"""Bộ đọc `.tex` -> cây tài liệu.

File `.tex` của dự án viết theo mẫu cố định trong `Sample/Project_Data_Structure.txt`,
nên **tập lệnh cần dịch là hữu hạn và biết trước** — đo trên 2180 khối `ex` chỉ
có 23 lệnh. Vì vậy bộ đọc này **không có nút "cất nguyên văn"**: gặp lệnh lạ thì
dừng và báo tên lệnh, để người bổ sung vào `KNOWN` rồi chạy lại, chứ không âm
thầm nuốt mất nội dung.
"""
import re

from ..figures import FigureStore
from ..schema import valid_tex_dimension
from .tex_presentation import PresentationSyntaxError, UnsupportedPresentation, read_minipage_spec
from ..font_sizes import SIZE_COMMANDS, font_size, validate_source_font_profile
from .tex_font_sizes import FONT_MARKER_RE, FontScopeError, annotate_font_sizes
from .tex_spacing import annotate_spacing, column_separators, TABLE_MARKER_RE, GAP_MARKER_RE, reject_external_spacing, reject_question_spacing
from ..spacing import length_spec
from ..table_captions import TABLE_CAPTION_RELATION, validate_table_caption

RE_EX = re.compile(r"\\begin\{ex\}(.*?)\\end\{ex\}", re.S)
RE_SOCHC = re.compile(r"\\sochc\s*\{(\d+)\}\s*\{")
RE_CHC = re.compile(r"\\begin\{chc\}(.*?)\\end\{chc\}", re.S)


class UnknownCommand(Exception):
    """Bộ đọc gặp lệnh chưa biết dịch."""


class BadSource(Exception):
    """File nguồn sai mẫu — để người sửa file, không đoán hộ."""


# Toàn bộ từ vựng bộ đọc hiểu. Xem mục 6 của docs/chuan-hoa-du-lieu.md.
KNOWN = {
    # cấu trúc đề — bóc ra thành cột quan hệ, không vào cây
    "begin", "end", "ex", "immini", "imminiL", "choice", "choiceTF", "shortans",
    "loigiai", "itemch", "itemchoice", "sochc", "chc", "True",
    # nội dung — thành nút trong cây
    "textbf", "textit", "underline", "textsubscript", "textsuperscript",
    "hline", "cline", "item", "itemize", "enumerate", "description",
    "tabular", "multicolumn", "includegraphics", "tikzpicture", "linewidth", "captionof", "captionsetup",
    # trình bày thuần — cố ý bỏ, xem "CSDL không chứa mẹo căn dòng"
    "vspace", "hspace", "centering", "raggedleft", "raggedright", "noindent", "center", "pandocbounded",
    "textcolor", "smallskip", "medskip", "bigskip", "par",
    "table", "multicols", "columnbreak",
    "minipage", "textwidth", "hfill", "dots", "footnotesize", "setlength", "tabcolsep",
}
KNOWN.update(SIZE_COMMANDS)


def unknown_commands(text):
    """Lệnh ngoài từ vựng, sau khi đã gỡ vùng toán và tikz."""
    t = re.sub(r"\\begin\{tikzpicture\}.*?\\end\{tikzpicture\}", " ", text, flags=re.S)
    t = re.sub(r"\$\$.*?\$\$|\$.*?\$", " ", t, flags=re.S)
    t = re.sub(r"\\\[.*?\\\]|\\\(.*?\\\)", " ", t, flags=re.S)
    t = re.sub(r"(?<!\\)%.*", "", t)
    t = _mask_list_option_groups(t)
    t = re.sub(r"\\\\", " ", t)            # ngắt dòng, không phải lệnh
    t = re.sub(r"\\[_&%#${}]", " ", t)     # ký tự đã thoát
    found = {}
    for pat in (r"\\([a-zA-Z]+)", r"\\begin\{([a-zA-Z*]+)\}"):
        for m in re.finditer(pat, t):
            if m.group(1) not in KNOWN:
                found[m.group(1)] = found.get(m.group(1), 0) + 1
    return found


def check_source(block):
    """Chỗ file `.tex` vi phạm mẫu — bắt sớm còn hơn đoán bừa."""
    body = re.sub(r"\\loigiai\s*\{.*", "", block, flags=re.S)
    for cmd in ("shortans", "choiceTF", "choice"):
        n = len(re.findall(rf"\\{cmd}\b", body))
        if n > 1:
            raise BadSource(f"có {n} lệnh \\{cmd} trong một câu, mẫu chỉ cho phép 1")


# ---------------------------------------------------------------- tiện ích ---

def bracket(text, start):
    """Đọc trọn cặp {...} bắt đầu tại dấu { ở `start`. Trả (ruột, vị trí })."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{" and (i == 0 or text[i - 1] != "\\"):
            depth += 1
        elif text[i] == "}" and text[i - 1] != "\\":
            depth -= 1
            if depth == 0:
                return text[start + 1:i], i
    return text[start + 1:], len(text)


def split_args(text, pos, n):
    """Đọc n cặp {...} liên tiếp kể từ `pos`."""
    args, i = [], pos
    for _ in range(n):
        b = text.find("{", i)
        if b < 0:
            break
        inner, end = bracket(text, b)
        args.append(inner)
        i = end + 1
    return args, i


# ------------------------------------------------------------------- hình ---

def extract_figures(text, figs):
    """Thay tikzpicture / includegraphics bằng ô giữ chỗ, đẩy hình sang kho."""
    holes = {}

    def keep(fid):
        key = f"\x00FIG{fid}\x00"
        holes[key] = fid
        return key

    text = re.sub(r"\\begin\{tikzpicture\}.*?\\end\{tikzpicture\}",
                  lambda m: keep(figs.add("tikz", raw_code=m.group(0))),
                  text, flags=re.S)

    def on_graphic(m):
        width = None
        ms = re.search(r"width\s*=\s*([\d.]+)\\linewidth", m.group(1) or "")
        if ms:
            width = float(ms.group(1))
        return keep(figs.add("graphic", storage_path=m.group(2), width=width))

    text = re.sub(r"\\includegraphics(\[[^\]]*\])?\{([^}]*)\}", on_graphic, text)

    # Thẻ `![](url)` do `utils/parse_visuals.py` đặt vào sau khi đã dựng TikZ ra
    # `.svg` và cất ảnh vào `storage/`. Tra ngược `url` ra hình đã có trong kho.
    text = re.sub(r"!\[[^\]]*\]\(([^)]+)\)",
                  lambda m: keep(figs.id_of(m.group(1))), text)
    return text, holes


# ------------------------------------------------------------ vùng bảo toàn ---

MATH_PATTERNS = [
    (r"\$\$(.*?)\$\$", True),
    (r"\\\[(.*?)\\\]", True),
    (r"\$(.*?)\$", False),
    (r"\\\((.*?)\\\)", False),
]


def protect_math(text, preserve_source=False):
    """Rút công thức ra khỏi dòng chữ trước khi đụng tới ngắt dòng."""
    store, n = {}, [0]

    def grab(display):
        def f(m):
            n[0] += 1
            key = f"\x00M{n[0]}\x00"
            store[key] = {"tex": m.group(1).strip(), "display": display}
            if preserve_source:
                store[key]["source"] = m.group(0)
            return key
        return f

    for pat, display in MATH_PATTERNS:
        text = re.sub(pat, grab(display), text, flags=re.S)
    return text, store


# nút nội dung 

MARK_OF = {
    "textbf": "bold",
    "textit": "italic",
    "underline": "underline",
    "textsubscript": "subscript",
    "textsuperscript": "superscript",
}


_PRESENTATION_LENGTH = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)\s*(?:pt|bp|cm|mm|in|em|ex|pc|dd|cc|sp)")
_NO_ARGUMENT_DECLARATIONS = {
    "par", "centering", "raggedleft", "raggedright", "footnotesize",
    "noindent", "smallskip", "medskip", "bigskip", "columnbreak", "hfill",
}


def _line_break_end(text, end):
    """Consume a literal line/row skip; its requested spacing is not retained."""
    match = re.match(r"[ \t]*\*?[ \t]*\[([^]]*)\]", text[end:])
    if match:
        if not _PRESENTATION_LENGTH.fullmatch(match.group(1).strip()):
            raise BadSource("khoảng cách sau ngắt dòng chưa hỗ trợ")
        return end + match.end()
    star = re.match(r"[ \t]*\*", text[end:])
    return end + star.end() if star else end


def _strip_comments(text):
    # Only minipage glue suppresses comment newlines, so comment-only lines do
    # not become false paragraph barriers. True blank lines still remain.
    bridge = r"(\\end\{minipage\})(?P<gap>(?:[ \t\n]+|\\hfill\b|%[^\n]*(?:\n|$))+)(?=\\begin\{minipage\})"
    def minipage_glue(match):
        gap = match.group('gap')
        # The first gap line begins after end{minipage}, not at a new physical
        # line. A later empty physical line is a real paragraph, even after %.
        blank_line = any(re.fullmatch(r"[ \t]*\n", line) for line in gap.splitlines(keepends=True)[1:])
        comment = r"%[^\n]*" if blank_line else r"%[^\n]*(?:\n|$)"
        return match.group(1) + re.sub(comment, "", gap)
    text = re.sub(bridge, minipage_glue, text)
    # Otherwise preserve the old comment-newline policy and escaped symbols.
    return re.sub(r"\\(?:[A-Za-z]+|.)|%[^\n]*",
                  lambda m: "" if m.group(0).startswith("%") else m.group(0), text)


def _normalize_text_presentation(text):
    # Math/figures are opaque. Tokenizing also protects a literal doubled slash.
    # Spacing assignments have already been consumed by the scoped annotator.
    # Named font declarations remain for the font-size annotator.
    out, pos = [], 0
    for match in re.finditer(r"\\(?:[A-Za-z]+|.)", text, re.S):
        if match.start() < pos:
            continue
        token, end = match.group(0), match.end()
        if token not in (r"\dots", r"\setlength"):
            continue
        replacement = "…" if token == r"\dots" else ""
        if token == r"\setlength":
            name, end = _table_group(text, end)
            value, end = _table_group(text, end)
            if name.strip() != r"\tabcolsep" or not _PRESENTATION_LENGTH.fullmatch(value.strip()):
                raise BadSource("chỉ hỗ trợ setlength{\\tabcolsep}{độ dài tường minh}")
        out.extend((text[pos:match.start()], replacement))
        pos = end
    out.append(text[pos:])
    return "".join(out)


def _strip_text_groups(text):
    """Unwrap balanced text groups; command arguments/escaped braces stay intact."""
    out, i = [], 0
    while i < len(text):
        if text[i] == "\\":
            command = re.match(r"\\(?:[A-Za-z]+|.)", text[i:], re.S)
            end = i + len(command.group(0)) if command else i + 1
            out.append(text[i:end])
            i = end
            if (not command or not command.group(0)[-1].isalpha()
                    or command.group(0)[1:] in _NO_ARGUMENT_DECLARATIONS):
                continue
            # Unknown command arguments must not silently become ordinary text.
            while i < len(text):
                start = i
                while start < len(text) and text[start].isspace():
                    start += 1
                if start >= len(text) or text[start] != "{":
                    break
                try:
                    _inner, end = _table_group(text, start)
                except BadSource:
                    break
                out.append(text[i:end])
                i = end
            continue
        if text[i] == "{":
            try:
                inner, end = _table_group(text, i)
            except BadSource:
                out.append(text[i])
                i += 1
                continue
            out.append(_strip_text_groups(inner))
            i = end
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def inline_nodes(text, math, holes):
    """Một đoạn -> danh sách nút chữ."""
    out = []
    active_font_size = None

    def unescape(s):
        s = re.sub(r"\\([_&%#${}])", r"\1", s)
        return s.replace("``", "\u201c").replace("''", "\u201d")

    def push_text(s, marks):
        s = unescape(_strip_text_groups(s))
        if s:
            node = {"type": "text", "text": s}
            if marks:
                node["marks"] = list(marks)
            if active_font_size is not None:
                node["font_size"] = dict(active_font_size)
            out.append(node)

    def walk(s, marks):
        nonlocal active_font_size
        s = _strip_text_groups(s)
        m = re.search(
            r"\\(textbf|textit|underline|textsubscript|textsuperscript)\{",
            s,
        )
        if m:
            inner, end = bracket(s, m.end() - 1)
            walk(s[:m.start()], marks)
            walk(inner, marks + [MARK_OF[m.group(1)]])
            walk(s[end + 1:], marks)
            return
        # Unwrap groups/formatting before splitting hard breaks, so a balanced
        # group or a style spanning multiple lines is not cut into stray braces.
        lines, breaks, start = [], [], 0
        for match in re.finditer(r"\\\\", s):
            if match.start() < start:
                continue
            lines.append(s[start:match.start()])
            start = _line_break_end(s, match.end())
            gap_match = GAP_MARKER_RE.match(s, start)
            breaks.append(math[gap_match.group()]["spacing_after"] if gap_match else None)
            if gap_match:
                start = gap_match.end()
        lines.append(s[start:])
        for i, line in enumerate(lines):
            if i:
                hard_break = {"type": "hard_break"}
                if breaks[i - 1] is not None:
                    hard_break["spacing_after"] = breaks[i - 1]
                out.append(hard_break)
                line = line.lstrip()
            if i + 1 < len(lines):
                line = line.rstrip()
            for piece in re.split(r"(\x00FS(?:[A-Za-z]+|_)\x00|\x00M\d+\x00|\x00FIG\d+\x00)", line):
                if not piece:
                    continue
                if FONT_MARKER_RE.fullmatch(piece):
                    name = FONT_MARKER_RE.fullmatch(piece).group(1)
                    active_font_size = None if name == "_" else font_size(name)
                elif piece in math:
                    node = {"type": "math", "tex": math[piece]["tex"]}
                    if "font_size" in math[piece]:
                        node["font_size"] = dict(math[piece]["font_size"])
                    out.append(node)
                elif piece in holes:
                    out.append({"type": "image_inline", "figure_id": holes[piece]})
                else:
                    # A single source newline remains an ordinary space.
                    push_text(re.sub(r"\s+", " ", piece), marks)

    walk(_strip_text_groups(text).strip(), [])
    if FONT_MARKER_RE.search(text):
        # Markers are invisible: trim only real line/paragraph boundaries, not
        # spaces joining text to math or to a differently styled run.
        for index, node in enumerate(out):
            if node.get('type') != 'text':
                continue
            if index == 0 or out[index - 1].get('type') == 'hard_break':
                node['text'] = node['text'].lstrip()
            if index == len(out) - 1 or out[index + 1].get('type') == 'hard_break':
                node['text'] = node['text'].rstrip()
        return [n for n in out if n.get('type') != 'text' or n['text']]
    return [n for n in out if n.get("type") != "text" or n["text"].strip()]


def _table_group(text, pos):
    """Read one required balanced argument; never accept a truncated table."""
    while pos < len(text) and text[pos].isspace():
        pos += 1
    if pos >= len(text) or text[pos] != "{":
        raise BadSource("bảng thiếu đối số {...}")
    start, depth, i = pos, 1, pos + 1
    while i < len(text):
        if text[i] == "\\":
            # A control symbol (including \\ and escaped braces) is atomic.
            command = re.match(r"\\(?:[A-Za-z]+|.)", text[i:], re.S)
            i += len(command.group(0)) if command else 1
            continue
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i], i + 1
        i += 1
    raise BadSource("đối số bảng thiếu dấu } đóng")


def _table_columns(spec):
    """Read column alignment and retain declared p/m/b widths independently."""
    align, widths, i = [], [], 0
    while i < len(spec):
        token = spec[i]
        i += 1
        if token.isspace() or token == "|":
            continue
        if token in "lcr":
            align.append(token)
            widths.append(None)
        elif token in "pmb":
            dimension, i = _table_group(spec, i)
            dimension = dimension.strip()
            if not valid_tex_dimension(dimension):
                raise BadSource(f"chiều rộng cột bảng chưa hỗ trợ: {dimension}")
            align.append("l")
            widths.append(dimension)
        elif token in "@!><":
            _, i = _table_group(spec, i)
        elif token == "*":
            count, i = _table_group(spec, i)
            repeated, i = _table_group(spec, i)
            if not count.strip().isdigit() or not 0 < int(count) <= 100:
                raise BadSource("số lần lặp cột bảng không hợp lệ")
            repeated_align, repeated_widths = _table_columns(repeated)
            align.extend(repeated_align * int(count))
            widths.extend(repeated_widths * int(count))
        else:
            raise BadSource(f"khai báo cột bảng chưa hỗ trợ: {token!r}")
    if not align:
        raise BadSource("bảng không có cột")
    return align, widths


def _table_align(spec):
    return _table_columns(spec)[0]


def _table_has_vertical_rules(spec):
    """Inspect preamble syntax, ignoring pipes inside spacing/style arguments."""
    i = 0
    while i < len(spec):
        token = spec[i]
        i += 1
        if token == "|":
            return True
        if token in "@!><pmb":
            _, i = _table_group(spec, i)
        elif token == "*":
            _, i = _table_group(spec, i)
            repeated, i = _table_group(spec, i)
            if _table_has_vertical_rules(repeated):
                return True
        elif token == "\\":
            command = re.match(r"(?:[A-Za-z]+|.)", spec[i:], re.S)
            i += len(command.group(0)) if command else 0
    return False


def _table_border_mode(spec, content):
    if _table_has_vertical_rules(spec):
        return "grid"
    for _, end, token in _table_tokens(content):
        if token in (r"\hline", r"\cline"):
            return "grid"
        if token == r"\multicolumn":
            _, end = _table_group(content, end)
            cell_spec, _ = _table_group(content, end)
            if _table_has_vertical_rules(cell_spec):
                return "grid"
    return "none"


def _table_tokens(value):
    """Yield top-level separators/commands, with groups and environments protected.

    Math and figures have already become opaque placeholders. All other control
    symbols are consumed atomically so \\& never becomes a column separator.
    """
    i, depth, stack = 0, 0, []
    while i < len(value):
        char = value[i]
        if char == "\\":
            command = re.match(r"\\(?:[A-Za-z]+|.)", value[i:], re.S)
            if not command:
                i += 1
                continue
            token, end = command.group(0), i + len(command.group(0))
            if token in (r"\begin", r"\end"):
                kind, end = _table_group(value, end)
                if token == r"\begin":
                    if kind not in ("tabular", "itemize", "enumerate", "description", "minipage"):
                        raise BadSource(f"môi trường trong ô bảng chưa hỗ trợ: {kind}")
                    stack.append(kind)
                elif not stack or stack.pop() != kind:
                    raise BadSource(f"môi trường bảng đóng không khớp: {kind}")
            elif not stack and depth == 0:
                yield i, end, token
            i = end
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                raise BadSource("ô bảng thừa dấu } đóng")
        elif char == "&" and depth == 0 and not stack:
            yield i, i + 1, "&"
        i += 1
    if depth or stack:
        raise BadSource("ô bảng có ngoặc hoặc môi trường chưa đóng")


def _table_split(value, separator):
    parts, start = [], 0
    for begin, end, token in _table_tokens(value):
        if token != separator:
            continue
        parts.append(value[start:begin])
        # Optional extra row spacing is presentation, not next-row text.
        if separator == r"\\":
            end = _line_break_end(value, end)
        start = end
    parts.append(value[start:])
    return parts


def _table_rows(value, math):
    """Retain the spacing belonging to each row terminator, including final row."""
    parts, start = [], 0
    for begin, end, token in _table_tokens(value):
        if token != r"\\":
            continue
        stop = _line_break_end(value, end)
        marker = GAP_MARKER_RE.match(value, stop)
        parts.append((value[start:begin], math[marker.group()]["spacing_after"] if marker else None))
        start = marker.end() if marker else stop
    parts.append((value[start:], None))
    return parts


def _table_strip_rules(value):
    cuts = []
    for begin, end, token in _table_tokens(value):
        if token == r"\hline":
            cuts.append((begin, end))
        elif token == r"\cline":
            extent, end = _table_group(value, end)
            if not re.fullmatch(r"\s*\d+\s*-\s*\d+\s*", extent):
                raise BadSource("đối số cline không hợp lệ")
            cuts.append((begin, end))
    for begin, end in reversed(cuts):
        value = value[:begin] + value[end:]
    return value.strip()


def _table_multicolumn(value, size=None):
    spans = [(begin, end) for begin, end, token in _table_tokens(value)
             if token == r"\multicolumn"]
    if not spans:
        return value, 1, None, None
    if len(spans) != 1:
        raise BadSource("nhiều multicolumn trong cùng một ô bảng")
    begin, end = spans[0]
    count, end = _table_group(value, end)
    spec, end = _table_group(value, end)
    inner, end = _table_group(value, end)
    if not count.strip().isdigit() or int(count) < 1:
        raise BadSource("colspan không hợp lệ")
    if len(_table_align(spec)) != 1:
        raise BadSource("multicolumn phải có đúng một kiểu cột")
    edges = column_separators(spec, _table_group, size)
    spacing = {key: val for key, val in (("left", edges[0]), ("right", edges[-1])) if val is not None}
    return value[:begin] + inner + value[end:], int(count), _table_align(spec)[0], spacing or None


def parse_tabular(body, math, holes):
    """Read a table without promoting nested commands to the outer cell."""
    # tabular's optional vertical-position argument precedes its column spec.
    option = re.match(r"\s*\[[tcb]\]", body)
    spec, end = _table_group(body, option.end() if option else 0)
    align, source_widths = _table_columns(spec)
    marker = TABLE_MARKER_RE.match(body, end)
    context = math[marker.group()]["spacing_context"] if marker else {}
    if marker:
        end = marker.end()
    separators = column_separators(spec, _table_group, context.get("font_size"))
    rows, row_gaps = [], []
    for raw, gap in _table_rows(body[end:], math):
        raw = _table_strip_rules(raw)
        if not raw:
            continue
        cells = []
        for cell in _table_split(raw, "&"):
            cell, span, cell_align, cell_spacing = _table_multicolumn(cell.strip(), context.get("font_size"))
            content = []
            for block in _parse_blocks(cell, math, holes):
                if block["type"] == "paragraph":
                    if content and content[-1].get("type") in ("text", "math", "hard_break", "image_inline"):
                        content.append({"type": "hard_break"})
                    content.extend(block["content"])
                elif block["type"] == "image":
                    # Keep the established table-cell image representation.
                    content.append({"type": "image_inline", "figure_id": block["figure_id"]})
                else:
                    content.append(block)
            c = {"content": content}
            if cell_align is not None:
                c["align"] = cell_align
            if span > 1:
                c["colspan"] = span
            if cell_spacing is not None:
                c["tex_spacing"] = cell_spacing
            cells.append(c)
        rows.append(cells)
        row_gaps.append(gap)
    if not rows:
        raise BadSource("bảng không có hàng nội dung")
    table = {"type": "table", "rows": rows, "align": align,
             "borders": _table_border_mode(spec, body[end:])}
    if any(width is not None for width in source_widths):
        table["column_widths"] = source_widths
    if context.get("tabcolsep") is not None or any(separators) or any(row_gaps):
        table["tex_spacing"] = {"tabcolsep": context.get("tabcolsep") or length_spec("6pt"),
                                "column_separators": separators, "row_gaps": row_gaps}
    return table


ENV_TOKEN_RE = re.compile(
    r"\\(?P<action>begin|end)\{(?P<kind>tabular|itemize|enumerate|description|minipage)\}"
)


def _top_level_items(body):
    """Tách `\\item` ở đúng cấp của list hiện tại.

    Regex `re.split(r"\\item")` cũ tách luôn item của list con, làm sót
    nguyên văn `\\begin{itemize}`/`\\end{itemize}` vào node text. Scanner này
    theo dõi stack môi trường nên chỉ nhận `\\item` khi stack đang rỗng.
    """
    token_re = re.compile(
        r"\\(?:(?P<action>begin|end)\{(?P<kind>tabular|itemize|enumerate|description|minipage)\}|(?P<item>item)\b)"
    )
    stack = []
    starts = []
    for m in token_re.finditer(body):
        if m.group("item"):
            if not stack:
                starts.append((m.start(), m.end()))
            continue
        if m.group("action") == "begin":
            stack.append(m.group("kind"))
        elif stack and stack[-1] == m.group("kind"):
            stack.pop()
    items = []
    for i, (_start, end) in enumerate(starts):
        stop = starts[i + 1][0] if i + 1 < len(starts) else len(body)
        item = body[end:stop].strip()
        if item:
            items.append(item)
    return items


def _leading_list_options(body):
    """Return a balanced leading option group and its end, without reading items.

    Braces protect commas/brackets; escaped control symbols are atomic.
    An unclosed group raises BadSource before the first item can be consumed.
    """
    start = len(body) - len(body.lstrip())
    if start == len(body) or body[start] != "[":
        return None, 0
    braces, brackets, i = 0, 1, start + 1
    while i < len(body):
        char = body[i]
        if char == "\\":
            token = re.match(r"\\(?:[A-Za-z]+|.)", body[i:], re.S)
            if token and token.group(0) == r"\item":
                raise BadSource("tùy chọn list thiếu dấu ] trước \\item")
            i += len(token.group(0)) if token else 1
            continue
        if char == "{":
            braces += 1
        elif char == "}":
            braces -= 1
            if braces < 0:
                raise BadSource("tùy chọn list có dấu } không cân bằng")
        elif not braces:
            if char == "[":
                brackets += 1
            elif char == "]":
                brackets -= 1
                if not brackets:
                    return body[start + 1:i], i + 1
        i += 1
    raise BadSource("tùy chọn list thiếu dấu ] đóng")


def _mask_list_option_groups(text):
    """Strict command checks ignore inert list options, never commands in items."""
    spans = []
    for match in re.finditer(r"\\begin\{(?:itemize|enumerate|description)\}", text):
        if spans and match.start() < spans[-1][1]:
            continue
        options, end = _leading_list_options(text[match.end():])
        if options is not None:
            spans.append((match.end(), match.end() + end))
    for start, end in reversed(spans):
        text = text[:start] + " " * (end - start) + text[end:]
    return text


def _list_option_values(options):
    """Split key=value entries only at commas outside balanced groups."""
    entries, start, braces, brackets, i = [], 0, 0, 0, 0
    while i < len(options):
        char = options[i]
        if char == "\\":
            token = re.match(r"\\(?:[A-Za-z]+|.)", options[i:], re.S)
            i += len(token.group(0)) if token else 1
            continue
        if char == "{":
            braces += 1
        elif char == "}":
            braces -= 1
        elif not braces:
            if char == "[":
                brackets += 1
            elif char == "]":
                brackets -= 1
            elif char == "," and not brackets:
                entries.append(options[start:i])
                start = i + 1
        i += 1
    entries.append(options[start:])
    for entry in entries:
        key, separator, value = entry.partition("=")
        if separator:
            yield key.strip(), value.strip()


def _unwrap_list_option(value):
    """Remove one value wrapper, preserving all whitespace inside that wrapper."""
    if not value.startswith("{"):
        return value
    braces, i = 0, 0
    while i < len(value):
        if value[i] == "\\":
            token = re.match(r"\\(?:[A-Za-z]+|.)", value[i:], re.S)
            i += len(token.group(0)) if token else 1
            continue
        if value[i] == "{":
            braces += 1
        elif value[i] == "}":
            braces -= 1
            if not braces:
                return value[1:i] if i == len(value) - 1 else value
        i += 1
    return value


def parse_list(body, ordered, math, holes, list_kind=None):
    """Retain label_format/start as source metadata, not yet consumed by writers.

    start is a signed integer (zero and negatives are retained). Labels are
    inert raw TeX; no expansion or counter interpretation occurs in the reader.
    """
    options, end = _leading_list_options(body)
    metadata = {}
    if options is not None:
        for key, value in _list_option_values(options):
            value = _unwrap_list_option(value)
            if key == "label":
                # Restore protected math's exact source only in this metadata.
                value = re.sub(r"\x00M\d+\x00", lambda m: math.get(m.group(0), {}).get("source", m.group(0)), value)
                metadata["label_format"] = value
            elif key == "start" and re.fullmatch(r"[+-]?[0-9]+", value.strip()):
                metadata["start"] = int(value.strip())
    items = _top_level_items(body[end:])
    blocks, labels = [], []
    for item in items:
        label, label_end = _leading_list_options(item)
        labels.append(inline_nodes(_unwrap_list_option(label), math, holes) if label is not None else None)
        blocks.append(_parse_blocks(item[label_end:], math, holes))
    if list_kind == "description":
        metadata["list_kind"] = "description"
        ordered = False
    if list_kind == "description" or any(label is not None for label in labels):
        metadata["item_labels"] = labels
    return {
        "type": "list",
        "ordered": ordered,
        "items": blocks,
        **metadata,
    }


def _split_top_level_envs(text):
    """Trả các đoạn `(kind, body)`; hỗ trợ begin/end lồng nhau cân bằng."""
    out = []
    pos = 0
    tokens = list(ENV_TOKEN_RE.finditer(text))
    i = 0
    while i < len(tokens):
        opening = tokens[i]
        if opening.group("action") != "begin":
            i += 1
            continue
        out.append(("text", text[pos:opening.start()]))
        stack = [opening.group("kind")]
        j = i + 1
        while j < len(tokens):
            tok = tokens[j]
            kind = tok.group("kind")
            if tok.group("action") == "begin":
                stack.append(kind)
            elif stack and stack[-1] == kind:
                stack.pop()
                if not stack:
                    out.append((opening.group("kind"), text[opening.end():tok.start()]))
                    pos = tok.end()
                    i = j + 1
                    break
            j += 1
        else:
            # Môi trường không đóng: giữ nguyên để validation phát hiện lệnh
            # cấu trúc còn sót, không âm thầm nuốt phần cuối trường.
            out.append(("text", text[opening.start():]))
            pos = len(text)
            i = len(tokens)
    out.append(("text", text[pos:]))
    return out


def _parse_text_blocks(body, math, holes):
    # Only unwrap figure-only lines. Math and TikZ are already opaque here.
    fig = r"\x00FIG\d+\x00"
    row = fig + rf"(?:\s*\\hfill?\b\s*{fig})+"
    body = re.sub(rf"\\centerline\s*\{{\s*({row}|{fig})\s*\}}", r"\n\n\1\n\n", body)
    body = re.sub(row, lambda m: "\n\n" + r"\hfil ".join(re.findall(fig, m[0])) + "\n\n", body)
    if re.search(r"\\captionsetup\b", body):
        raise BadSource("captionsetup chỉ hỗ trợ ngay trước captionof* của bảng trong minipage")
    if re.search(r"\\captionof\b", body):
        raise BadSource("captionof* chỉ hỗ trợ cặp bảng–chú thích tường minh trong minipage")
    content = []
    if (FONT_MARKER_RE.search(body)
            or any("font_size" in value and key in body for key, value in math.items())):
        # A size group may span blank paragraphs/display math. Consume its
        # balanced wrapper before paragraph splitting; markers retain scope.
        body = _strip_text_groups(body)
    body = re.sub(r"\\(?:centering|raggedleft|raggedright)\b", "", body)
    # Một hình chiếm trọn dòng nguồn là một khối riêng, kể cả khi tác giả
    # không chèn dòng trống trước/sau nó. Nếu không tách tại đây, quy tắc
    # chuẩn hóa ``\n`` đơn trong ``inline_nodes`` sẽ ghép ``chữ / hình /
    # chữ`` thành một paragraph và biến hình thành ``image_inline``.
    # Hình thực sự nằm giữa chữ trên cùng một dòng vẫn giữ nguyên dạng inline.
    body = re.sub(
        r"(?m)^[ \t]*((?:\x00FIG\d+\x00[ \t]*)+)$",
        r"\n\n\1\n\n",
        body,
    )
    for para in re.split(r"\n[ \t]*\n", body):
        para = para.strip()
        if not para:
            continue
        if re.fullmatch(row, para):
            content.append({"type": "paragraph", "align": "center", "content": [
                {"type": "image_inline", "figure_id": holes[key]}
                for key in re.findall(fig, para)
            ]})
            continue
        if re.fullmatch(r"(\x00FIG\d+\x00\s*)+", para):
            for k in re.findall(r"\x00FIG\d+\x00", para):
                content.append({"type": "image", "figure_id": holes[k]})
            continue
        if para in math and math[para]["display"]:
            node = {"type": "math_block", "tex": math[para]["tex"]}
            if "font_size" in math[para]:
                node["font_size"] = dict(math[para]["font_size"])
            content.append(node)
            continue
        nodes = inline_nodes(para, math, holes)
        if nodes:
            content.append({"type": "paragraph", "content": nodes})
    return content


def _parse_blocks(text, math, holes):
    content = []
    parts = _split_top_level_envs(text)
    parts = _unwrap_environment_groups(parts)
    i = 0
    while i < len(parts):
        kind, body = parts[i]
        if kind == "minipage":
            columns = []
            while i < len(parts):
                current_kind, current_body = parts[i]
                if (current_kind == "text" and i + 1 < len(parts)
                        and parts[i + 1][0] == "minipage" and _minipage_separator(current_body)):
                    i += 1
                    continue
                if current_kind != "minipage":
                    break
                columns.append(_parse_minipage(current_body, math, holes))
                i += 1
            content.append({"type": "columns", "columns": columns})
            continue
        if kind == "tabular":
            content.append(parse_tabular(body, math, holes))
        elif kind in ("itemize", "enumerate", "description"):
            content.append(parse_list(body, kind == "enumerate", math, holes,
                                      list_kind="description" if kind == "description" else None))
        else:
            content.extend(_parse_text_blocks(body, math, holes))
        i += 1
    return content


def _minipage_separator(text):
    # A real paragraph break or intervening prose is not horizontal glue.
    return not re.search(r"\n[ \t]*\n", text) and not re.sub(r"\\hfill\b", "", text).strip()


def _unwrap_environment_groups(parts):
    """Remove bare grouping braces spanning blocks, after table headers are split."""
    stack, cuts = [], {}
    for index, (kind, body) in enumerate(parts):
        if kind != "text":
            continue
        i, command_end = 0, None
        while i < len(body):
            if body[i] == "\\":
                command = re.match(r"\\(?:[A-Za-z]+|.)", body[i:], re.S)
                end = i + len(command.group(0)) if command else i + 1
                command_end = (end if command and command.group(0)[-1].isalpha()
                               and command.group(0)[1:] not in _NO_ARGUMENT_DECLARATIONS else None)
                i = end
                continue
            if body[i] == "{":
                argument = command_end is not None and not body[command_end:i].strip()
                stack.append((index, i, argument))
                command_end = None
            elif body[i] == "}" and stack:
                opening_index, opening_pos, argument = stack.pop()
                if opening_index != index and not argument:
                    cuts.setdefault(opening_index, set()).add(opening_pos)
                    cuts.setdefault(index, set()).add(i)
            elif not body[i].isspace():
                command_end = None
            i += 1
    return [(kind, "".join(c for j, c in enumerate(body) if j not in cuts.get(i, set())))
            for i, (kind, body) in enumerate(parts)]


def _parse_minipage(body, math, holes):
    """Một ``minipage`` -> một cột chuẩn hóa, không giữ mẹo LaTeX thô."""
    try:
        spec, end = read_minipage_spec(body)
        # Width context resolution is a later phase; keep the existing ratio
        # contract while retaining all optional header arguments as metadata.
        if spec.width.reference not in {"linewidth", "textwidth"}:
            raise UnsupportedPresentation(f"chiều rộng minipage tuyệt đối chưa được TreeDoc hỗ trợ: {spec.width.raw}")
    except (PresentationSyntaxError, UnsupportedPresentation) as exc:
        raise BadSource(str(exc)) from exc

    width = spec.width.value
    inner = body[end:]
    relation = False
    caption_align = None
    setups = list(re.finditer(r"\\captionsetup\b", inner))
    commands = list(re.finditer(r"\\captionof\b", inner))
    if setups and not commands:
        raise BadSource("captionsetup chỉ hỗ trợ ngay trước captionof* của bảng trong minipage")
    if commands:
        if len(commands) != 1:
            raise BadSource("minipage chỉ hỗ trợ một captionof* của bảng")
        command = commands[0]
        cursor = command.end()
        # Font-scope annotation inserts markers before punctuation/text, even
        # between a control word and its star/arguments. They are syntax here;
        # markers inside the caption itself remain intact for inline parsing.
        def skip_syntax_space(position):
            while position < len(inner):
                marker = FONT_MARKER_RE.match(inner, position)
                if marker:
                    position = marker.end()
                elif inner[position].isspace():
                    position += 1
                else:
                    break
            return position
        caption_start = command.start()
        if setups:
            if len(setups) != 1 or setups[0].start() >= command.start():
                raise BadSource("captionsetup của bảng phải xuất hiện một lần ngay trước captionof*")
            setup = setups[0]
            setup_cursor = skip_syntax_space(setup.end())
            if setup_cursor >= len(inner) or inner[setup_cursor] != "{":
                raise BadSource("captionsetup yêu cầu đối số justification")
            options, close = bracket(inner, setup_cursor)
            if close >= len(inner):
                raise BadSource("captionsetup thiếu ngoặc đóng")
            setup_options = {}
            for option in FONT_MARKER_RE.sub("", options).split(","):
                pair = re.fullmatch(r"\s*([A-Za-z]+)\s*=\s*([A-Za-z]+)\s*", option)
                if pair is None or pair.group(1) in setup_options:
                    raise BadSource("captionsetup có tùy chọn sai cú pháp hoặc trùng lặp")
                setup_options[pair.group(1)] = pair.group(2)
            alignments = {"raggedright": "left", "centering": "center",
                          "raggedleft": "right", "justified": "justify"}
            if (set(setup_options) - {"justification", "singlelinecheck"}
                    or setup_options.get("justification") not in alignments
                    or ("singlelinecheck" in setup_options
                        and setup_options["singlelinecheck"] != "false")):
                raise BadSource("captionsetup chỉ hỗ trợ justification và singlelinecheck=false")
            if skip_syntax_space(close + 1) != command.start():
                raise BadSource("captionsetup phải nằm ngay trước captionof* của bảng")
            caption_align = alignments[setup_options["justification"]]
            caption_start = setup.start()
        cursor = skip_syntax_space(cursor)
        if cursor >= len(inner) or inner[cursor] != "*":
            raise BadSource("Chỉ hỗ trợ captionof* không đánh số; captionof đánh số chưa được hỗ trợ")
        cursor += 1
        arguments = []
        for _ in range(2):
            cursor = skip_syntax_space(cursor)
            if cursor >= len(inner) or inner[cursor] != "{":
                raise BadSource("captionof* yêu cầu {table}{chú thích}")
            value, close = bracket(inner, cursor)
            if close >= len(inner):
                raise BadSource("captionof* thiếu ngoặc đóng")
            arguments.append(value)
            cursor = close + 1
        if FONT_MARKER_RE.sub("", arguments[0]) != "table":
            raise BadSource("captionof* hiện chỉ hỗ trợ table")
        # A leading declaration in the caption argument belongs to that
        # paragraph, independently of the minipage's block alignment. Retain
        # font markers and remove only the declaration before parsing content.
        declaration = re.search(r"\\(centering|raggedleft|raggedright)\b", arguments[1])
        if declaration and not FONT_MARKER_RE.sub("", arguments[1][:declaration.start()]).strip():
            if caption_align is not None:
                raise BadSource("caption có khai báo căn lề xung đột với captionsetup")
            caption_align = {"centering": "center", "raggedleft": "right", "raggedright": "left"}[declaration.group(1)]
            arguments[1] = arguments[1][:declaration.start()] + arguments[1][declaration.end():]
        inner = inner[:caption_start] + "\n\n" + arguments[1] + "\n\n" + inner[cursor:]
        relation = True
    if re.search(r"\\centering\b", inner):
        align = "center"
    elif re.search(r"\\raggedleft\b", inner):
        align = "right"
    else:
        align = "left"
    inner = re.sub(r"\\(?:centering|raggedleft|raggedright)\b", "", inner)
    # Preserve the existing export's top alignment when syntax omits position;
    # this compatibility default is separate from the raw spec, which is None.
    valign = spec.position or "t"
    metadata = {"width": spec.width.raw}
    for key, value in zip(("position", "height", "inner_position"), spec.optional_arguments):
        metadata[key] = value
    column = {
        "width": width,
        "align": align,
        "valign": {"t": "top", "c": "center", "b": "bottom"}[valign],
        "content": _parse_blocks(inner, math, holes),
        "minipage": metadata,
    }
    if relation:
        column["table_caption"] = dict(TABLE_CAPTION_RELATION)
        if caption_align is not None and len(column["content"]) == 2 and column["content"][1].get("type") == "paragraph":
            column["content"][1]["align"] = caption_align
        try:
            validate_table_caption(column)
        except PresentationSyntaxError as exc:
            raise BadSource(str(exc)) from exc
    return column


def to_doc(text, holes=None, side="center"):
    """Ruột một trường (chuỗi LaTeX) -> cây tài liệu."""
    holes = holes or {}
    try:
        validate_source_font_profile(text)
    except ValueError as exc:
        raise BadSource(str(exc)) from exc
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _strip_comments(text)
    text, math = protect_math(text, preserve_source=True)
    try:
        text = annotate_spacing(text, math, _table_group)
    except ValueError as exc:
        raise BadSource(str(exc)) from exc
    text = _normalize_text_presentation(text)
    text = re.sub(r"\\vspace\{[^}]*\}|\\noindent", "", text)  # mẹo căn dòng
    try:
        text = annotate_font_sizes(text, math, _table_group)
    except (FontScopeError, PresentationSyntaxError) as exc:
        raise BadSource(str(exc)) from exc

    # Vỏ bọc trình bày: gỡ vỏ, giữ ruột. `center` vì các nút khối vốn đã căn
    # giữa; `table` vì nó chỉ bọc ngoài `tabular`; `multicols` vì chia cột là
    # việc của bộ ghi, không phải dữ liệu.
    text = re.sub(r"\\begin\{center\}|\\end\{center\}", "", text)
    text = re.sub(r"\\begin\{table\}(\[[^\]]*\])?|\\end\{table\}", "", text)
    text = re.sub(r"\\begin\{multicols\*?\}\{\d+\}|\\end\{multicols\*?\}", "", text)
    text = re.sub(r"\\columnbreak", "", text)

    # `\centering` trong minipage được `_parse_minipage` đổi thành thuộc tính
    # cột. Lệnh còn lại ngoài minipage chưa mang ý nghĩa dữ liệu nên bỏ.
    # Không bỏ sớm hơn, nếu không sẽ mất căn giữa riêng của từng cột.

    content = _parse_blocks(text, math, holes)

    doc = {"type": "doc"}
    if side != "center":
        doc["side"] = side
    doc["content"] = content
    return doc


def read_field(text, figs=None):
    """Điểm vào cho MỘT trường đã tách sẵn (cột trong CSDL, ô soạn thảo)."""
    figs = figs if figs is not None else FigureStore()
    clean, holes = extract_figures(text or "", figs)
    return to_doc(clean, holes), figs


# ------------------------------------------------------------- bóc một câu ---

def parse_one(block, holes, qtype=None):
    """Ruột MỘT câu — đã gỡ hình, đã tách khỏi `\\sochc`."""
    reject_question_spacing(block, _table_group)
    rec = {"layout_type": "normal", "side": "center", "solution_side": "center"}

    # 1. lời giải ra trước. Bóc sót thì lời giải lọt vào content, lộ đáp án.
    solution = ""
    m = re.search(r"\\loigiai\s*\{", block)
    if m:
        solution, end = bracket(block, m.end() - 1)
        block = block[:m.start()] + block[end + 1:]

    # 2. immini bao ngoài phần đề
    mi = re.search(r"\\immini(L?)\s*(\[[^\]]*\])?\s*\{", block)
    if mi:
        rec["side"] = "left" if mi.group(1) == "L" else "right"
        args, end = split_args(block, mi.end() - 1, 2)
        body, figure = (args + ["", ""])[:2]
        rec["layout_type"] = ("immini_all"
                              if re.search(r"\\choice|\\choiceTF|\\shortans", body)
                              else "immini_content")
        # dòng TRỐNG chứ không phải một \n: hình phải là đoạn riêng, nếu không
        # nó lọt vào cùng đoạn với chữ và thành image_inline
        block = block[:mi.start()] + body + "\n\n" + figure + "\n\n" + block[end + 1:]

    ms = re.search(r"\\immini(L?)\s*(\[[^\]]*\])?\s*\{", solution)
    if ms:
        rec["solution_side"] = "left" if ms.group(1) == "L" else "right"
        args, end = split_args(solution, ms.end() - 1, 2)
        body, figure = (args + ["", ""])[:2]
        solution = solution[:ms.start()] + body + "\n\n" + figure + "\n\n" + solution[end + 1:]

    # 3. phương án. Câu cha `st` chỉ mang phần dẫn.
    options = []
    if qtype == "st":
        rec.update(question_type="st",
                   content_doc=to_doc(block, holes, rec["side"]),
                   solution_doc=to_doc(solution, holes, rec["solution_side"]),
                   options=[])
        return rec

    qtype = qtype or "oe"
    mc = re.search(r"\\choiceTF\s*(\[[^\]]*\])?", block)
    if mc:
        qtype = "tf"
        options, end = split_args(block, mc.end(), 4)
        block = block[:mc.start()] + block[end + 1:]
    else:
        mc = re.search(r"\\choice\b\s*(\[[^\]]*\])?", block)
        if mc:
            qtype = "mc"
            options, end = split_args(block, mc.end(), 4)
            block = block[:mc.start()] + block[end + 1:]
        else:
            msa = re.search(r"\\shortans\s*(\[[^\]]*\])?\s*\{", block)
            if msa:
                qtype = "sa"
                ans, end = bracket(block, msa.end() - 1)
                options = [ans]
                block = block[:msa.start()] + block[end + 1:]

    # 4. \itemch trong lời giải -> giải thích từng ý
    explains = []
    mi2 = re.search(r"\\begin\{itemchoice\}(.*?)\\end\{itemchoice\}", solution, re.S)
    if mi2:
        explains = [x.strip() for x in re.split(r"\\itemch\b", mi2.group(1))][1:]
        solution = solution[:mi2.start()] + solution[mi2.end():]

    rec["question_type"] = qtype
    rec["content_doc"] = to_doc(block, holes, rec["side"])
    rec["solution_doc"] = to_doc(solution, holes, rec["solution_side"])
    rec["options"] = []
    for i, opt in enumerate(options):
        row = {"order_index": i,
               "is_correct": "\\True" in opt,
               "content_doc": to_doc(opt.replace("\\True", ""), holes)}
        if i < len(explains):
            row["explaination_doc"] = to_doc(explains[i], holes)
        rec["options"].append(row)
    return rec


def read_tex_block(block, figs=None, strict=True):
    """Một `\\begin{ex}` -> DANH SÁCH câu.

    Câu thường ra một phần tử. Câu chùm `\\sochc{n}{dẫn}` ra n+1 phần tử: một
    câu cha mang phần dẫn, và n câu con nối qua `parent_id`.
    """
    figs = figs if figs is not None else FigureStore()
    if strict:
        bad = unknown_commands(block)
        if bad:
            raise UnknownCommand(", ".join(f"\\{k}\u00d7{v}" for k, v in sorted(bad.items())))
        if not RE_SOCHC.search(block):
            check_source(block)

    block, holes = extract_figures(block, figs)

    m = RE_SOCHC.search(block)
    if not m:
        return [parse_one(block, holes)], figs

    stem, end = bracket(block, m.end() - 1)
    parent = parse_one(stem, holes, qtype="st")
    parent["is_parent"] = True
    kids = [parse_one(c, holes) for c in RE_CHC.findall(block[end + 1:])]
    return [parent] + kids, figs


def read_tex_file(path_or_text, strict=True):
    """Cả file `.tex` -> danh sách (danh sách câu, kho hình) theo từng khối ex."""
    text = path_or_text
    if "\n" not in text and len(text) < 400 and r"\begin{" not in text:
        with open(text, encoding="utf-8", errors="replace") as f:
            text = f.read()
    validate_source_font_profile(text)
    reject_external_spacing(text)
    return [read_tex_block(b, strict=strict) for b in RE_EX.findall(text)]
