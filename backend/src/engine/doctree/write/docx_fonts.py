"""Embed fonts used by Word text without changing document or MathType parts.

Full font files are obfuscated per OOXML. Missing or unembeddable fonts are
reported and skipped; package errors retain the original DOCX.
"""
from __future__ import annotations
import hashlib
import io
import logging
import os
from functools import lru_cache
import json
from pathlib import Path, PurePosixPath
import posixpath
import stat
import uuid
import zipfile

try:
    from fontTools.ttLib import TTFont
except ImportError:  # Preserve export when deployment dependencies are incomplete.
    TTFont = None
from lxml import etree

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
P = 'http://schemas.openxmlformats.org/package/2006/relationships'
C = 'http://schemas.openxmlformats.org/package/2006/content-types'
FONT_REL = R + '/font'
FONT_TABLE_REL = R + '/fontTable'
SETTINGS_REL = R + '/settings'
FONT_TYPE = 'application/vnd.openxmlformats-officedocument.obfuscatedFont'
FONT_TABLE_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.fontTable+xml'
SETTINGS_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml'
FONT_TABLE = 'word/fontTable.xml'
FONT_RELS = 'word/_rels/fontTable.xml.rels'
DOC_RELS = 'word/_rels/document.xml.rels'
SETTINGS = 'word/settings.xml'
TYPES = '[Content_Types].xml'
SLOTS = ('embedRegular', 'embedBold', 'embedItalic', 'embedBoldItalic')
ALLOWED_XML = {FONT_TABLE, FONT_RELS, DOC_RELS, SETTINGS, TYPES}


class FontEmbeddingError(ValueError):
    pass


def sha(data):
    return hashlib.sha256(data).hexdigest()


def xml(data, root_tag=None):
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        root = etree.fromstring(data, parser)
    except etree.XMLSyntaxError as error:
        raise FontEmbeddingError('Malformed XML: ' + str(error)) from error
    if root.getroottree().docinfo.doctype or any(isinstance(n, etree._Entity) for n in root.iter()):
        raise FontEmbeddingError('DTD/entity XML is forbidden')
    if root_tag and root.tag != root_tag:
        raise FontEmbeddingError('Unexpected XML root: ' + root.tag)
    return root


def serialize(root):
    return etree.tostring(root, xml_declaration=True, encoding='UTF-8', standalone=True)


def _read_package(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
        names = [item.filename for item in infos]
        if len(set(name.casefold() for name in names)) != len(names):
            raise FontEmbeddingError('Duplicate/case-colliding ZIP part')
        if sum(item.file_size for item in infos) > 200 * 1024 * 1024:
            raise FontEmbeddingError('Package exceeds embedding size limit')
        for item in infos:
            name = item.filename
            if name.startswith('/') or '\\' in name or '..' in PurePosixPath(name).parts or ':' in name:
                raise FontEmbeddingError('Unsafe package part: ' + name)
            if item.flag_bits & 1 or stat.S_ISLNK(item.external_attr >> 16):
                raise FontEmbeddingError('Encrypted/symlink ZIP part is unsupported')
            if name.casefold().startswith('_xmlsignatures/'):
                raise FontEmbeddingError('Signed DOCX is unsupported; embedding would invalidate signatures')
        parts = {item.filename: archive.read(item) for item in infos}
        for name, raw in parts.items():
            if name.endswith('.xml') or name.endswith('.rels'):
                xml(raw)
        if TYPES not in parts or 'word/document.xml' not in parts:
            raise FontEmbeddingError('Not a supported DOCX package')
        return infos, parts


def package(data):
    try:
        return _read_package(data)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, EOFError) as error:
        raise FontEmbeddingError('Malformed/unreadable ZIP package: ' + str(error)) from error


def obfuscate_font(data: bytes, font_key: str) -> bytes:
    if len(data) < 32:
        raise FontEmbeddingError('Font must contain at least 32 bytes')
    try:
        key = uuid.UUID(font_key.strip('{}')).bytes[::-1]
    except (ValueError, AttributeError) as error:
        raise FontEmbeddingError('Invalid font obfuscation GUID') from error
    result = bytearray(data)
    for i in range(32):
        result[i] ^= key[i % 16]
    return bytes(result)


def _font_metadata_bytes(data):
    try:
        with TTFont(io.BytesIO(data), lazy=False) as font:
            if 'OS/2' not in font or 'head' not in font or 'maxp' not in font or 'name' not in font:
                raise FontEmbeddingError('Font lacks required sfnt tables')
            families = sorted({n.toUnicode() for n in font['name'].names if n.nameID in (1, 16)})
            styles = sorted({n.toUnicode() for n in font['name'].names if n.nameID in (2, 17)})
            return {'sha256': sha(data), 'size': len(data), 'families': families, 'styles': styles,
                    'fsType': int(font['OS/2'].fsType), 'glyphs': int(font['maxp'].numGlyphs),
                    'sfnt_readable': True}
    except FontEmbeddingError:
        raise
    except Exception as error:
        raise FontEmbeddingError('Invalid/unreadable sfnt font: ' + str(error)) from error


def check_font_permissions(data: bytes) -> dict:
    info = _font_metadata_bytes(data)
    bits = info['fsType']
    if bits & 0x0002:
        raise FontEmbeddingError('Restricted License embedding flag is set')
    if bits & 0x0200:
        raise FontEmbeddingError('Bitmap-only embedding is unsupported')
    if bits & ~0x030F:
        raise FontEmbeddingError('Unknown fsType bits; refusing embedding')
    if bits & 1:
        raise FontEmbeddingError('Reserved fsType bit 0; refusing embedding')
    info.update({'permission_status': 'embedding_flags_permit',
                 'no_subsetting': bool(bits & 0x0100), 'full_font_unchanged': True,
                 'distribution_permission': 'NOT_ESTABLISHED', 'flags_modified': False})
    return info


def rel_map(root):
    result = {}
    for node in root:
        rid = node.get('Id')
        if node.tag != '{' + P + '}Relationship' or not rid or rid in result:
            raise FontEmbeddingError('Invalid/duplicate relationship ID')
        result[rid] = node
    return result


def resolve(part, rel):
    if rel.get('TargetMode') == 'External':
        raise FontEmbeddingError('External font/metadata relationship is unsupported')
    raw = rel.get('Target', '')
    if not raw or '\\' in raw or '?' in raw or '#' in raw or '%' in raw:
        raise FontEmbeddingError('Unsafe font/metadata relationship target')
    target = posixpath.normpath(raw.lstrip('/') if raw.startswith('/') else posixpath.join(posixpath.dirname(part), raw))
    if target.startswith('../') or target == '..' or ':' in target:
        raise FontEmbeddingError('Relationship escapes package')
    return target


def content_types(root):
    result = {}
    for node in root:
        if node.tag == '{' + C + '}Default':
            key = ('default', (node.get('Extension') or '').casefold())
        elif node.tag == '{' + C + '}Override':
            key = ('override', (node.get('PartName') or '').casefold())
        else:
            raise FontEmbeddingError('Invalid content type element')
        if not key[1] or key in result:
            raise FontEmbeddingError('Duplicate/invalid content type')
        result[key] = node
    return result


def part_type(root, name):
    entries = content_types(root)
    override = entries.get(('override', ('/' + name).casefold()))
    default = entries.get(('default', PurePosixPath(name).suffix.lstrip('.').casefold()))
    return (override if override is not None else default).get('ContentType') if override is not None or default is not None else None


def inspect_existing(parts):
    types = xml(parts[TYPES], '{' + C + '}Types')
    content_types(types)
    if FONT_RELS in parts and FONT_TABLE not in parts:
        raise FontEmbeddingError('Orphan fontTable relationships')
    if FONT_TABLE not in parts:
        return {}
    table = xml(parts[FONT_TABLE], '{' + W + '}fonts')
    rels = rel_map(xml(parts[FONT_RELS], '{' + P + '}Relationships')) if FONT_RELS in parts else {}
    slots = {}
    families = set()
    for font in table:
        if font.tag != '{' + W + '}font':
            raise FontEmbeddingError('Invalid font table child')
        family = font.get('{' + W + '}name')
        if not family or family.casefold() in families:
            raise FontEmbeddingError('Duplicate/empty font family')
        families.add(family.casefold())
        for node in font:
            slot = etree.QName(node).localname
            if slot not in SLOTS:
                continue
            key = (family, slot)
            if key in slots:
                raise FontEmbeddingError('Duplicate existing font style slot')
            rid = node.get('{' + R + '}id')
            if rid not in rels or rels[rid].get('Type') != FONT_REL:
                raise FontEmbeddingError('Missing/wrong existing font relationship')
            part = resolve(FONT_TABLE, rels[rid])
            if part not in parts or part_type(types, part) != FONT_TYPE:
                raise FontEmbeddingError('Missing font part or invalid font content type')
            font_key = node.get('{' + W + '}fontKey', '')
            try:
                decoded = obfuscate_font(parts[part], font_key)
            except (ValueError, AttributeError) as error:
                raise FontEmbeddingError('Invalid embedded font key') from error
            info = _font_metadata_bytes(decoded)
            slots[key] = {'family': family, 'slot': slot, 'part': part, 'relationship_id': rid,
                          'font_key': font_key, 'decoded_sha256': info['sha256'], 'metadata': info,
                          'subsetted': node.get('{' + W + '}subsetted')}
    return slots


def next_rid(root):
    existing = set(rel_map(root))
    index = 1
    while 'rId' + str(index) in existing:
        index += 1
    return 'rId' + str(index)


def ensure_metadata_relation(root, kind, target, part, parts):
    matches = [node for node in root if node.get('Type') == kind]
    if len(matches) > 1:
        raise FontEmbeddingError('Multiple singleton metadata relationships')
    if matches:
        if resolve('word/document.xml', matches[0]) != part or part not in parts:
            raise FontEmbeddingError('Conflicting/dangling metadata relationship')
        return False
    etree.SubElement(root, '{' + P + '}Relationship', Id=next_rid(root), Type=kind, Target=target)
    return True


def ensure_override(root, part, value):
    entries = content_types(root)
    existing = entries.get(('override', ('/' + part).casefold()))
    if existing is not None:
        if existing.get('ContentType') != value:
            raise FontEmbeddingError('Conflicting content type for ' + part)
        return False
    etree.SubElement(root, '{' + C + '}Override', PartName='/' + part, ContentType=value)
    return True


def settings_flag(root, name, enabled):
    nodes = root.findall('{' + W + '}' + name)
    if len(nodes) > 1:
        raise FontEmbeddingError('Duplicate embedding setting')
    node = nodes[0] if nodes else None
    actual = node is not None and node.get('{' + W + '}val', 'true').lower() in ('1', 'true', 'on')
    if actual == enabled:
        return False
    if node is None:
        node = etree.Element('{' + W + '}' + name)
        # CT_Settings: these flags follow view/zoom and precede borders/defaultTabStop.
        early = {'writeProtection', 'view', 'zoom', 'removePersonalInformation', 'removeDateAndTime',
                 'doNotDisplayPageBoundaries', 'displayBackgroundShape', 'printPostScriptOverText',
                 'printFractionalCharacterWidth', 'printFormsData', 'embedTrueTypeFonts', 'embedSystemFonts', 'saveSubsetFonts'}
        rank = {'embedTrueTypeFonts': 0, 'embedSystemFonts': 1, 'saveSubsetFonts': 2}
        index = 0
        for child in root:
            local = etree.QName(child).localname
            if local not in early or local in rank and rank[local] > rank[name]:
                break
            index += 1
        root.insert(index, node)
    node.set('{' + W + '}val', 'true' if enabled else 'false')
    return True


def _embed_registry(docx_bytes: bytes, registry: list[dict]):
    infos, before = package(docx_bytes)
    parts = dict(before)
    existing = inspect_existing(parts)
    for entry in existing.values():
        bits = entry['metadata']['fsType']
        if bits & (0x0002 | 0x0200):
            raise FontEmbeddingError('Existing restricted/bitmap-only embedded font is unsupported')
        if bits & ~0x030F or bits & 1:
            raise FontEmbeddingError('Existing font has unresolved fsType bits')
    table = xml(parts[FONT_TABLE], '{' + W + '}fonts') if FONT_TABLE in parts else etree.Element('{' + W + '}fonts', nsmap={'w': W, 'r': R})
    rels = xml(parts[FONT_RELS], '{' + P + '}Relationships') if FONT_RELS in parts else etree.Element('{' + P + '}Relationships', nsmap={None: P})
    doc_rels = xml(parts[DOC_RELS], '{' + P + '}Relationships') if DOC_RELS in parts else etree.Element('{' + P + '}Relationships', nsmap={None: P})
    rel_map(rels); rel_map(doc_rels)
    for kind, expected in ((FONT_TABLE_REL, FONT_TABLE), (SETTINGS_REL, SETTINGS)):
        matches = [node for node in doc_rels if node.get('Type') == kind]
        if len(matches) > 1 or any(resolve('word/document.xml', node) != expected or expected not in parts for node in matches):
            raise FontEmbeddingError('Conflicting/dangling existing metadata relationship')
    for node in rels:
        if node.get('Type') != FONT_REL or resolve(FONT_TABLE, node) not in parts:
            raise FontEmbeddingError('Invalid/dangling existing font relationship')
    types = xml(parts[TYPES], '{' + C + '}Types')
    settings = xml(parts[SETTINGS], '{' + W + '}settings') if SETTINGS in parts else etree.Element('{' + W + '}settings', nsmap={'w': W})
    changed = set()
    results = []
    known_parts = {entry['decoded_sha256']: entry for entry in existing.values()}
    registry_slots = set()
    for requested in registry:
        family, slot = requested['family'], requested['slot']
        if slot not in SLOTS or (family.casefold(), slot) in registry_slots:
            raise FontEmbeddingError('Invalid/duplicate requested registry slot')
        registry_slots.add((family.casefold(), slot))
        raw = Path(requested['path']).read_bytes()
        if sha(raw) != requested['sha256']:
            raise FontEmbeddingError('Source font hash changed: ' + requested['path'])
        info = check_font_permissions(raw)
        if family.casefold() not in {value.casefold() for value in info['families']}:
            raise FontEmbeddingError('Requested family does not match actual source font names')
        current = existing.get((family, slot))
        if current is not None:
            if current['decoded_sha256'] != info['sha256'] or current['subsetted'] in ('1', 'true', 'on'):
                raise FontEmbeddingError('Existing font slot conflicts with requested full font')
            results.append({**requested, 'status': 'already_present', 'part': current['part'], 'font_key': current['font_key'], 'metadata': info})
            continue
        font = next((node for node in table if node.get('{' + W + '}name') == family), None)
        if font is None:
            if any(node.get('{' + W + '}name', '').casefold() == family.casefold() for node in table):
                raise FontEmbeddingError('Font family case collision')
            font = etree.SubElement(table, '{' + W + '}font', {'{' + W + '}name': family})
        reused = known_parts.get(info['sha256'])
        if reused:
            part, key, rid = reused['part'], reused['font_key'], reused['relationship_id']
        else:
            part = 'word/fonts/efp_' + info['sha256'] + '.odttf'
            if any(name.casefold() == part.casefold() for name in parts):
                raise FontEmbeddingError('New font part collides with existing package part')
            key = '{' + str(uuid.uuid4()).upper() + '}'
            parts[part] = obfuscate_font(raw, key)
            rid = next_rid(rels)
            etree.SubElement(rels, '{' + P + '}Relationship', Id=rid, Type=FONT_REL, Target='fonts/' + PurePosixPath(part).name)
            changed.add(FONT_RELS)
            known_parts[info['sha256']] = {'part': part, 'font_key': key, 'relationship_id': rid}
        etree.SubElement(font, '{' + W + '}' + slot, {'{' + R + '}id': rid, '{' + W + '}fontKey': key})
        # Only move embedding children, retaining all existing non-embedding metadata.
        embeds = [node for node in font if etree.QName(node).localname in SLOTS]
        for node in embeds:
            font.remove(node)
        for node in sorted(embeds, key=lambda n: SLOTS.index(etree.QName(n).localname)):
            font.append(node)
        changed.add(FONT_TABLE)
        results.append({**requested, 'status': 'added', 'part': part, 'font_key': key, 'metadata': info})
    if ensure_metadata_relation(doc_rels, FONT_TABLE_REL, 'fontTable.xml', FONT_TABLE, {**parts, FONT_TABLE: b''}):
        changed.add(DOC_RELS)
    if ensure_metadata_relation(doc_rels, SETTINGS_REL, 'settings.xml', SETTINGS, {**parts, SETTINGS: b''}):
        changed.add(DOC_RELS)
    if ensure_override(types, FONT_TABLE, FONT_TABLE_TYPE):
        changed.add(TYPES)
    if ensure_override(types, SETTINGS, SETTINGS_TYPE):
        changed.add(TYPES)
    entries = content_types(types)
    odttf = entries.get(('default', 'odttf'))
    if odttf is not None and odttf.get('ContentType') != FONT_TYPE:
        raise FontEmbeddingError('Conflicting odttf content type')
    if odttf is None:
        etree.SubElement(types, '{' + C + '}Default', Extension='odttf', ContentType=FONT_TYPE)
        changed.add(TYPES)
    for flag, value in [('embedTrueTypeFonts', True), ('embedSystemFonts', True), ('saveSubsetFonts', False)]:
        if settings_flag(settings, flag, value):
            changed.add(SETTINGS)
    roots = {FONT_TABLE: table, FONT_RELS: rels, DOC_RELS: doc_rels, TYPES: types, SETTINGS: settings}
    for name in changed:
        parts[name] = serialize(roots[name])
    output = docx_bytes
    if changed or parts.keys() != before.keys():
        target = io.BytesIO()
        with zipfile.ZipFile(target, 'w') as archive:
            for item in infos:
                archive.writestr(item, parts[item.filename])
            for name in sorted(set(parts) - set(before)):
                archive.writestr(name, parts[name], compress_type=zipfile.ZIP_DEFLATED)
        output = target.getvalue()
    _, actual = package(output)
    verified = inspect_existing(actual)
    for result in results:
        key = (result['family'], result['slot'])
        if verified[key]['decoded_sha256'] != result['sha256']:
            raise FontEmbeddingError('Output deobfuscation does not match source font')
    entry_report = []
    for name in sorted(set(before) | set(actual)):
        old, new = before.get(name), actual.get(name)
        same = old == new if old is not None else False
        if old is not None and not same and name not in ALLOWED_XML:
            raise FontEmbeddingError('Unrelated ZIP entry changed: ' + name)
        entry_report.append({'part': name, 'before_sha256': sha(old) if old is not None else None,
                             'after_sha256': sha(new) if new is not None else None, 'unchanged': same})
    return output, {'input_sha256': sha(docx_bytes), 'output_sha256': sha(output), 'input_size': len(docx_bytes), 'output_size': len(output),
        'fonts': results, 'unique_requested_files': len({item['sha256'] for item in registry}),
        'changed_existing_parts': sorted(name for name in before if before[name] != actual[name]),
        'added_parts': sorted(set(actual) - set(before)), 'entry_verification': entry_report,
        'unrelated_entries_preserved': True, 'font_bytes_or_flags_modified': False,
        'visual_word_wmf_pdf': 'NOT_PERFORMED', 'native_mathtype_editability': 'NOT_PERFORMED'}


LOGGER = logging.getLogger(__name__)
FONT_EXTENSIONS = frozenset({'.ttf', '.otf'})


def _system_font_directories():
    if os.name == 'nt':
        roots = [Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts']
        if os.environ.get('LOCALAPPDATA'):
            roots.append(Path(os.environ['LOCALAPPDATA']) / 'Microsoft/Windows/Fonts')
        return roots
    return [Path('/usr/share/fonts'), Path('/usr/local/share/fonts'),
            Path.home() / '.local/share/fonts', Path.home() / '.fonts',
            Path('/Library/Fonts'), Path('/System/Library/Fonts'),
            Path.home() / 'Library/Fonts']


def _registered_font_files():
    """Windows can register a font outside the conventional font directories."""
    if os.name != 'nt':
        return []
    import winreg
    files = []
    key_name = r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts'
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, key_name) as key:
                index = 0
                while True:
                    try:
                        _, value, _ = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    index += 1
                    if isinstance(value, str):
                        path = Path(os.path.expandvars(value))
                        if not path.is_absolute():
                            path = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / path
                        files.append(path)
        except OSError:
            continue
    return files


def discover_font_files(font_directories=None):
    """Enumerate fonts afresh, so newly installed fonts need no process restart.

    An explicit directory list isolates discovery for callers/tests. In normal
    exports EXAMFORGE_FONT_DIRS adds to the operating system font locations.
    Font collections and web fonts are deliberately not repackaged as TTFs.
    """
    if font_directories is None:
        extras = [Path(p.strip()) for p in os.environ.get('EXAMFORGE_FONT_DIRS', '').split(os.pathsep) if p.strip()]
        roots = extras + _system_font_directories()
        files = _registered_font_files()
    else:
        roots = [Path(p) for p in font_directories]
        files = []
    # Explicit/additional locations have priority over installed duplicates.
    candidates = []
    for root in roots:
        try:
            candidates.extend(sorted(root.rglob('*')) if root.is_dir() else [root])
        except OSError:
            continue
    candidates.extend(files)
    seen = set()
    result = []
    for path in candidates:
        try:
            key = os.path.normcase(str(path.resolve()))
            if path.suffix.lower() in FONT_EXTENSIONS and path.is_file() and key not in seen:
                result.append(path)
                seen.add(key)
        except OSError:
            continue
    return result


@lru_cache(maxsize=4096)
def _cached_font_metadata(path, modified_ns, size):
    del modified_ns, size  # They are part of the cache key, not font contents.
    if TTFont is None:
        raise FontEmbeddingError('fontTools is not installed')
    with TTFont(path, lazy=True) as font:
        if not {'name', 'OS/2', 'head', 'glyf'}.issubset(font.keys()):
            raise FontEmbeddingError('Only sfnt fonts with TrueType outlines are supported')
        families = sorted({n.toUnicode() for n in font['name'].names if n.nameID in (1, 16)})
        style = int(font['head'].macStyle)
        return {'families': families, 'bold': bool(style & 1), 'italic': bool(style & 2),
                'fsType': int(font['OS/2'].fsType)}


def font_metadata(path):
    path = Path(path).resolve()
    stat_result = path.stat()
    return dict(_cached_font_metadata(str(path), stat_result.st_mtime_ns, stat_result.st_size))


def find_font(family, bold, italic, font_directories=None):
    for path in discover_font_files(font_directories):
        try:
            info = font_metadata(path)
        except Exception:
            continue  # An unrelated malformed/unsupported installed font is ignored.
        if (bool(bold), bool(italic)) == (info['bold'], info['italic']) and family.casefold() in {
            name.casefold() for name in info['families']
        }:
            return path
    return None


def embed_document_fonts(docx_bytes: bytes, logger=None, *, font_directories=None) -> bytes:
    """Embed eligible fonts used by Word text, retaining every other part.

    Source fonts must exist on the export host. This never looks inside OLE,
    OMML or preview images, never changes font licensing flags, and never
    substitutes another font. Missing/unembeddable styles are warnings rather
    than an export failure. A failed package transaction returns the input.
    """
    log = logger if logger is not None else LOGGER
    if TTFont is None:
        log.warning('Word font embedding skipped: install requirements/document.txt (fontTools missing)')
        return docx_bytes
    try:
        from .docx_font_usage import collect_used_fonts
        _, parts = package(docx_bytes)
        existing = inspect_existing(parts)
        present = {(family.casefold(), slot) for family, slot in existing}
        requested = collect_used_fonts(parts)
        registry = []
        for family, bold, italic in sorted(requested):
            slot = ('embedBoldItalic' if bold and italic else 'embedBold' if bold else
                    'embedItalic' if italic else 'embedRegular')
            if (family.casefold(), slot) in present:
                continue
            path = find_font(family, bold, italic, font_directories)
            if path is None:
                log.warning('Word font embedding skipped: %s (%s), matching font file not found', family, slot)
                continue
            try:
                raw = path.read_bytes()
                check_font_permissions(raw)
            except Exception as error:
                log.warning('Word font embedding skipped: %s (%s): %s', family, slot, error)
                continue
            registry.append({'family': family, 'slot': slot, 'path': str(path), 'sha256': sha(raw)})
        if not registry:
            return docx_bytes
        output, report = _embed_registry(docx_bytes, registry)
        log.info('Word fonts embedded: %d styles, %d unique font files', len(registry), report['unique_requested_files'])
        return output
    except Exception as error:
        log.warning('Word font embedding skipped; preserving original DOCX: %s', error)
        return docx_bytes

