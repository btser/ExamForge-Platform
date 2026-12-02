"""Restricted LaTeX list markers for plain-text DOCX paragraphs.

Only per-node metadata is available here: global setlist/renewcommand definitions
are deliberately not inferred. Unsupported commands fail rather than leak TeX.
"""
from __future__ import annotations
import re


class ListLabelError(ValueError):
    """The source list marker cannot be represented without guessing."""


_COUNTER = re.compile(r"\\(arabic|alph|Alph|roman|Roman)\*")
_MARKS = {'textbf': 'bold', 'textit': 'italic', 'underline': 'underline',
          'textsubscript': 'subscript', 'textsuperscript': 'superscript'}
_LITERALS = {'textbullet': '•', 'textendash': '–', 'textemdash': '—',
             'textasteriskcentered': '∗', 'textperiodcentered': '·',
             'textbackslash': '\\', 'textbraceleft': '{', 'textbraceright': '}',
             'textasciitilde': '~', 'textasciicircum': '^', 'ldots': '…'}


def counter_text(kind, value):
    if not isinstance(value, int) or isinstance(value, bool):
        raise ListLabelError('List start/counter must be an integer, not bool')
    if kind == 'arabic':
        return str(value)
    if kind in ('alph', 'Alph'):
        if not 0 <= value <= 26:
            raise ListLabelError('LaTeX alphabetic list counters require 0..26 (not Excel AA)')
        return chr((ord('a') if kind == 'alph' else ord('A')) + value - 1) if value else ''
    if kind in ('roman', 'Roman'):
        if value <= 0:
            return ''
        if value > 1_000_000:
            raise ListLabelError('Roman list label exceeds the supported size limit')
        result = []
        for number, token in ((1000,'M'),(900,'CM'),(500,'D'),(400,'CD'),(100,'C'),(90,'XC'),
                              (50,'L'),(40,'XL'),(10,'X'),(9,'IX'),(5,'V'),(4,'IV'),(1,'I')):
            count, value = divmod(value, number)
            result.append(token * count)
        text = ''.join(result)
        return text.lower() if kind == 'roman' else text
    raise ListLabelError(f'Unsupported list counter: {kind}')


def format_label(template, value):
    """Return inline marker nodes; counter expansion never evaluates TeX code."""
    if not isinstance(template, str):
        raise ListLabelError('label_format must be a string')
    expanded = _COUNTER.sub(lambda match: counter_text(match.group(1), value), template)
    from ..read.tex import protect_math
    source, maths = protect_math(expanded)

    def parse(index, marks=(), grouped=False):
        nodes = []
        active = tuple(marks)
        def text(value):
            if not value:
                return
            if nodes and nodes[-1]['type'] == 'text' and nodes[-1].get('marks', []) == list(active):
                nodes[-1]['text'] += value
            else:
                node = {'type': 'text', 'text': value}
                if active:
                    node['marks'] = list(active)
                nodes.append(node)
        while index < len(source):
            token = re.match(r'\x00M[0-9]+\x00', source[index:])
            if token:
                key = token.group(0)
                nodes.append({'type': 'math', 'tex': maths[key]['tex']})
                index += len(key)
                continue
            char = source[index]
            if char == '}':
                if not grouped:
                    raise ListLabelError('Unbalanced closing brace in list label')
                return nodes, index + 1
            if char == '{':
                inner, index = parse(index + 1, active, True)
                nodes.extend(inner)
                continue
            if char == '\\':
                match = re.match(r'\\([A-Za-z]+|.)', source[index:], re.S)
                if not match:
                    raise ListLabelError('Incomplete command in list label')
                command = match.group(1)
                index += len(match.group(0))
                if command in '%_&#${} ':
                    text(command)
                    continue
                if command in _LITERALS:
                    text(_LITERALS[command])
                    if command.isalpha():
                        while index < len(source) and source[index].isspace(): index += 1
                    continue
                if command in ('normalfont', 'bfseries', 'mdseries', 'itshape', 'upshape'):
                    if command == 'normalfont': active = ()
                    elif command == 'bfseries': active = tuple(dict.fromkeys((*active, 'bold')))
                    elif command == 'itshape': active = tuple(dict.fromkeys((*active, 'italic')))
                    elif command == 'mdseries': active = tuple(mark for mark in active if mark != 'bold')
                    else: active = tuple(mark for mark in active if mark != 'italic')
                    while index < len(source) and source[index].isspace(): index += 1
                    continue
                if command in _MARKS or command in ('textnormal', 'textrm'):
                    while index < len(source) and source[index].isspace(): index += 1
                    if index == len(source) or source[index] != '{':
                        raise ListLabelError(f'List label command \\{command} needs a group')
                    nested = () if command in ('textnormal', 'textrm') else tuple(dict.fromkeys((*active, _MARKS[command])))
                    if {'subscript', 'superscript'} <= set(nested):
                        raise ListLabelError('Conflicting subscript/superscript list label')
                    inner, index = parse(index + 1, nested, True)
                    nodes.extend(inner)
                    continue
                raise ListLabelError(f'Unsupported TeX command in list label: \\{command}')
            if char in '$\x00' or char in '\r\n':
                raise ListLabelError('Unbalanced math or line break in list label')
            text('\u00a0' if char == '~' else char)
            index += 1
        if grouped:
            raise ListLabelError('Unclosed brace in list label')
        return nodes, index
    nodes, _ = parse(0)
    return nodes


def marker_for_item(node, value, enum_depth, item_depth):
    """Render one automatic marker. Explicit item_labels are handled upstream."""
    if node.get('list_kind') == 'description':
        return []
    if 'label_format' in node:
        if not node.get('ordered') and isinstance(node['label_format'], str) and _COUNTER.search(node['label_format']):
            raise ListLabelError('Counter-based label_format requires an ordered enumerate list')
        return format_label(node['label_format'], value)
    if node.get('ordered'):
        defaults = (r'\arabic*.', r'(\alph*)', r'\roman*.', r'\Alph*.')
        if not 1 <= enum_depth <= len(defaults):
            raise ListLabelError('LaTeX enumerate nesting exceeds four levels')
        return format_label(defaults[enum_depth - 1], value)
    defaults = ('•', '–', '∗', '·')
    if not 1 <= item_depth <= len(defaults):
        raise ListLabelError('LaTeX itemize nesting exceeds four levels')
    marker = {'type': 'text', 'text': defaults[item_depth - 1]}
    if item_depth == 2:
        marker['marks'] = ['bold']
    return [marker]
