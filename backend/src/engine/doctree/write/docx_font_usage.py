"""Resolve fonts used by visible Word runs, independently of equation rendering."""
from __future__ import annotations
import posixpath
from lxml import etree
W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
NS = {'w': W, 'a': A}

def _xml(raw):
    root = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
    if root.getroottree().docinfo.doctype:
        raise ValueError('DTD is unsupported')
    return root

def _val(node, default=None):
    return node.get('{'+W+'}val', default) if node is not None else default

def _on(node):
    return _val(node, 'true').lower() not in ('0', 'false', 'off', 'no')

def _apply(state, props, style=False):
    if props is None:
        return
    fonts = props.find('{'+W+'}rFonts')
    if fonts is not None:
        for slot in ('ascii', 'hAnsi', 'eastAsia', 'cs'):
            theme = 'cstheme' if slot == 'cs' else slot+'Theme'
            plain, themed = fonts.get('{'+W+'}'+slot), fonts.get('{'+W+'}'+theme)
            if plain:
                state[slot] = ('plain', plain)
            if themed:
                state[slot] = ('theme', themed)
    for name in ('b', 'i', 'bCs', 'iCs'):
        node = props.find('{'+W+'}'+name)
        if node is not None:
            enabled = _on(node)
            if style:
                if enabled:
                    state[name] = not state.get(name, False)
            else:
                state[name] = enabled
    for name in ('cs', 'rtl'):
        node = props.find('{'+W+'}'+name)
        if node is not None:
            state['force_'+name] = _on(node)
    lang = props.find('{'+W+'}lang')
    if lang is not None:
        for key in ('eastAsia', 'bidi'):
            value = lang.get('{'+W+'}'+key)
            if value:
                state['lang_'+key] = value

def _script(char):
    n = ord(char)
    if n < 128:
        return 'ascii'
    if 0x590 <= n <= 0x109f or 0x1780 <= n <= 0x17ff or 0xfb1d <= n <= 0xfdff or 0xfe70 <= n <= 0xfeff:
        return 'cs'
    if 0x2e80 <= n <= 0xa4cf or 0xac00 <= n <= 0xd7af or 0xf900 <= n <= 0xfaff or 0xff00 <= n <= 0xffef or 0x20000 <= n <= 0x3134f or 0x3040 <= n <= 0x30ff:
        return 'eastAsia'
    return 'hAnsi'

def _metadata_part(parts, kind, fallback):
    raw = parts.get('word/_rels/document.xml.rels')
    if raw:
        matches = [n for n in _xml(raw) if n.get('Type', '').endswith('/'+kind)]
        if len(matches) > 1:
            raise ValueError('Ambiguous '+kind+' relationship')
        if matches:
            node = matches[0]
            if node.get('TargetMode') == 'External':
                raise ValueError('External '+kind+' relationship')
            target = node.get('Target', '')
            if not target or '\\' in target or '%' in target or '?' in target or '#' in target:
                raise ValueError('Unsafe '+kind+' relationship')
            name = posixpath.normpath(target.lstrip('/') if target.startswith('/') else 'word/'+target)
            if name.startswith('../') or name not in parts:
                raise ValueError('Missing '+kind+' part')
            return name
    return fallback if fallback in parts else None

def collect_used_fonts(parts):
    """Return {(family, bold, italic)} for actual Word text/symbol runs.

    ``parts`` maps ZIP part names to bytes. Math and OLE content are excluded;
    actual Word runs inside text boxes are included. Drawing font definitions
    are not scanned. Conditional table-style and numbering-label fonts are not
    inferred: those require Word layout, so only actual run content is used.
    """
    style_part = _metadata_part(parts, 'styles', 'word/styles.xml')
    styles_root = _xml(parts[style_part]) if style_part else None
    styles = {}
    defaults = {}
    if styles_root is not None:
        for node in styles_root.findall('{'+W+'}style'):
            sid = node.get('{'+W+'}styleId')
            if sid:
                if sid in styles:
                    raise ValueError('Duplicate Word style ID')
                styles[sid] = node
            if node.get('{'+W+'}default') in ('1', 'true', 'on'):
                kind = node.get('{'+W+'}type')
                if kind in defaults:
                    raise ValueError('Multiple default Word styles')
                defaults[kind] = sid
    themes = {}
    theme_part = _metadata_part(parts, 'theme', 'word/theme/theme1.xml')
    if theme_part:
        theme = _xml(parts[theme_part])
        for prefix, tag in (('major', 'majorFont'), ('minor', 'minorFont')):
            group = theme.find('.//{'+A+'}'+tag)
            if group is None:
                continue
            for suffix, child in (('Ascii', 'latin'), ('HAnsi', 'latin'), ('EastAsia', 'ea'), ('Bidi', 'cs')):
                node = group.find('{'+A+'}'+child)
                if node is not None and node.get('typeface'):
                    themes[prefix+suffix] = node.get('typeface')
            for node in group.findall('{'+A+'}font'):
                themes[prefix+':'+node.get('script', '')] = node.get('typeface')
    def cascade(state, sid, expected):
        chain, seen = [], set()
        while sid:
            if sid in seen:
                raise ValueError('Cyclic Word style inheritance')
            seen.add(sid)
            style = styles.get(sid)
            if style is None:
                return False
            if style.get('{'+W+'}type') != expected:
                return False
            chain.append(style)
            sid = _val(style.find('{'+W+'}basedOn'))
        for style in reversed(chain):
            _apply(state, style.find('{'+W+'}rPr'), style=True)
        return True
    base = {}
    if styles_root is not None:
        _apply(base, styles_root.find('w:docDefaults/w:rPrDefault/w:rPr', NS))
    result = set()
    for name, raw in parts.items():
        if not (name == 'word/document.xml' or name.startswith(('word/header', 'word/footer', 'word/footnotes', 'word/endnotes', 'word/comments')) and name.endswith('.xml')):
            continue
        root = _xml(raw)
        for run in root.iter('{'+W+'}r'):
            if any(etree.QName(a).namespace == 'http://schemas.openxmlformats.org/officeDocument/2006/math' or a.tag == '{'+W+'}object' for a in run.iterancestors()):
                continue
            text = ''.join(n.text or '' for n in run if n.tag in ('{'+W+'}t', '{'+W+'}delText'))
            symbols = run.findall('{'+W+'}sym')
            if not text.strip() and not symbols:
                continue
            state = dict(base)
            paragraph = next((a for a in run.iterancestors('{'+W+'}p')), None)
            table = next((a for a in run.iterancestors('{'+W+'}tbl')), None)
            if table is not None:
                table_style = _val(table.find('w:tblPr/w:tblStyle', NS), defaults.get('table'))
                if table_style and not cascade(state, table_style, 'table'):
                    continue
            pstyle = _val(paragraph.find('w:pPr/w:pStyle', NS), defaults.get('paragraph')) if paragraph is not None else defaults.get('paragraph')
            if pstyle and not cascade(state, pstyle, 'paragraph'):
                continue
            direct = run.find('{'+W+'}rPr')
            charstyle = _val(direct.find('{'+W+'}rStyle'), defaults.get('character')) if direct is not None else defaults.get('character')
            if charstyle and not cascade(state, charstyle, 'character'):
                continue
            _apply(state, direct)
            slots = {_script(c) for c in text if not c.isspace()}
            if state.get('force_cs') or state.get('force_rtl'):
                slots = {'cs'} if slots else set()
            for slot in slots:
                binding = state.get(slot)
                if binding is None:
                    continue
                mode, family = binding
                if mode == 'theme':
                    theme_key = family
                    family = themes.get(theme_key)
                    if not family and slot in ('eastAsia', 'cs'):
                        lang = state.get('lang_eastAsia' if slot == 'eastAsia' else 'lang_bidi', '').lower()
                        script = next((code for prefix, code in (('zh-cn','Hans'),('zh-sg','Hans'),('zh-tw','Hant'),('zh-hk','Hant'),('ja','Jpan'),('ko','Hang'),('ar','Arab'),('fa','Arab'),('he','Hebr')) if lang.startswith(prefix)), None)
                        if script:
                            family = themes.get(('major' if theme_key.startswith('major') else 'minor')+':'+script)
                if family:
                    complex_script = slot == 'cs'
                    result.add((family, bool(state.get('bCs' if complex_script else 'b', False)), bool(state.get('iCs' if complex_script else 'i', False))))
            for symbol in symbols:
                family = symbol.get('{'+W+'}font')
                if family:
                    result.add((family, bool(state.get('b', False)), bool(state.get('i', False))))
    return result
