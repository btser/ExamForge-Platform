import argparse
import atexit
import ctypes
import hashlib
import os
import re
import shutil
import struct
import tempfile
import time
import zipfile
import copy
from pathlib import Path, PurePosixPath

import olefile
from lxml import etree


NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "v": "urn:schemas-microsoft-com:vml",
    "o": "urn:schemas-microsoft-com:office:office",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
}

MTXFM_LOCAL = -3
MTXFM_FILE = -4
MTXFM_MTEF = 4
MTXFM_PICT = 6
MTXFM_PREF_EXISTING = 1
MTXFM_PREF_MTDEFAULT = 2
CACHE_VERSION = "mt6-factory-v3-placeable-wmf-mapping"
CACHE_HEADER = struct.Struct("<8siii")
CACHE_MAGIC = b"MTCACHE1"
_PERSISTENT_DLL = None
_PERSISTENT_CONNECTED = False


def _disconnect_persistent() -> None:
    """Đóng đúng một Native API session khi tiến trình worker dừng."""
    global _PERSISTENT_DLL, _PERSISTENT_CONNECTED
    if _PERSISTENT_DLL is None or not _PERSISTENT_CONNECTED:
        return
    try:
        _PERSISTENT_DLL.MTAPIDisconnect()
    except OSError:
        pass
    finally:
        _PERSISTENT_CONNECTED = False


atexit.register(_disconnect_persistent)


def extract_mtef(ole_path: Path) -> bytes:
    with olefile.OleFileIO(ole_path) as ole:
        native = ole.openstream("Equation Native").read()
    header_size = struct.unpack_from("<H", native, 0)[0]
    data_size = struct.unpack_from("<I", native, 8)[0]
    return native[header_size : header_size + data_size]


def _equation_preference_mode(mtef: bytes) -> int:
    """Honor a generated equation's non-default FULL size, not Factory's 12pt.

    Read only the v5 definition prefix. Do not scan character payloads for
    tag bytes or depend on optional TeX-source metadata. Other equations keep
    the legacy Factory Settings path. This does not change application prefs.
    """
    try:
        if len(mtef) < 7 or mtef[0] != 5:
            return MTXFM_PREF_MTDEFAULT
        pos = mtef.index(0, 5) + 2  # application key, then equation options
        while pos < len(mtef):
            tag = mtef[pos]
            pos += 1
            if tag == 18:  # EQN_PREFS: options, size-count, packed dimensions
                if pos + 2 >= len(mtef) or mtef[pos + 1] == 0:
                    break
                start = pos + 2
                digits = []
                for i in range(32):  # bounded first dimension, including unit
                    packed = mtef[start + i // 2]
                    nibble = packed >> 4 if i % 2 == 0 else packed & 15
                    if i == 0:
                        if nibble != 2:  # point dimension
                            break
                    elif nibble == 15:
                        value = float("".join(digits))
                        if 0 < value <= 65535 / 32 and value != 12:
                            return MTXFM_PREF_EXISTING
                        break
                    elif nibble <= 9:
                        digits.append(str(nibble))
                    elif nibble == 10:
                        digits.append(".")
                    else:
                        break
                break
            if tag == 19:  # ENCODING_DEF, null-terminated name
                pos = mtef.index(0, pos) + 1
            elif tag == 17:  # FONT_DEF, encoding index and name
                pos += 3 if mtef[pos] == 255 else 1
                pos = mtef.index(0, pos) + 1
            elif tag == 8:  # FONT_STYLE_DEF
                pos += 2
            elif tag >= 100:  # length-prefixed future record (e.g. TeX source)
                pos += 1 + mtef[pos]
            else:
                break
    except (IndexError, ValueError):
        pass
    return MTXFM_PREF_MTDEFAULT


def _set_equation_preferences(dll, mtef: bytes) -> int:
    # Select for every render: a persistent session may alternate sizes.
    return dll.MTXFormSetPrefs(_equation_preference_mode(mtef), None)


def is_font_available(face: str) -> bool:
    """Check GDI's resolved face rather than accepting its silent fallback font."""
    if os.name != "nt":
        return False
    from ctypes import wintypes

    class LogFont(ctypes.Structure):
        _fields_ = [(name, wintypes.LONG) for name in (
            "height", "width", "escapement", "orientation", "weight")]
        _fields_ += [(name, wintypes.BYTE) for name in (
            "italic", "underline", "strikeout", "charset", "out_precision",
            "clip_precision", "quality", "pitch_family")]
        _fields_ += [("face", wintypes.WCHAR * 32)]

    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    gdi.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    gdi.CreateCompatibleDC.restype = ctypes.c_void_p
    gdi.CreateFontIndirectW.argtypes = [ctypes.POINTER(LogFont)]
    gdi.CreateFontIndirectW.restype = ctypes.c_void_p
    gdi.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    gdi.SelectObject.restype = ctypes.c_void_p
    gdi.GetTextFaceW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    gdi.GetTextFaceW.restype = ctypes.c_int
    gdi.DeleteObject.argtypes = [ctypes.c_void_p]
    gdi.DeleteDC.argtypes = [ctypes.c_void_p]
    description = LogFont()
    description.height = -16
    description.weight = 400
    description.charset = 1
    description.face = face
    dc = gdi.CreateCompatibleDC(None)
    font = gdi.CreateFontIndirectW(ctypes.byref(description))
    if not dc or not font:
        if font:
            gdi.DeleteObject(font)
        if dc:
            gdi.DeleteDC(dc)
        return False
    previous = gdi.SelectObject(dc, font)
    try:
        actual = ctypes.create_unicode_buffer(128)
        return bool(gdi.GetTextFaceW(dc, len(actual), actual)) and actual.value.casefold() == face.casefold()
    finally:
        gdi.SelectObject(dc, previous)
        gdi.DeleteObject(font)
        gdi.DeleteDC(dc)


def fallback_slot_indices(doc_tree, objects, fallback_count: int) -> list[int]:
    """Keep native failures aligned when Java has already retained some OMML."""
    slots = doc_tree.xpath(
        "//w:object[o:OLEObject and v:shape/v:imagedata] | //m:oMathPara | //m:oMath[not(ancestor::m:oMathPara)]",
        namespaces=NS,
    )
    if len(slots) != fallback_count:
        raise RuntimeError(f"Equation slots={len(slots)} do not match OMML fallback count={fallback_count}")
    positions = {node: index for index, node in enumerate(slots)}
    return [positions[obj] for obj in objects]


def restore_omml_fallback(obj, fallback_nodes, slot: int, index: int, reason: str, skipped) -> None:
    if not fallback_nodes:
        raise RuntimeError(f"Formula {index}: {reason}; original OMML is unavailable")
    run = obj.getparent()
    while run is not None and run.tag != f"{{{NS['w']}}}r":
        run = run.getparent()
    if run is None or run.getparent() is None:
        raise RuntimeError(f"Formula {index}: cannot locate run for OMML fallback")
    run.getparent().replace(run, copy.deepcopy(fallback_nodes[slot]))
    if not any(item.get("index") == index for item in skipped):
        skipped.append({"index": index, "reason": reason})


def target_path(base: Path, target: str) -> Path:
    return base.joinpath(*PurePosixPath(target).parts)


def set_style_size(style: str, width_pt: float, height_pt: float) -> str:
    fields = [part for part in style.split(";") if part]
    output = []
    seen_width = seen_height = False
    for field in fields:
        key = field.split(":", 1)[0].strip().lower()
        if key == "width":
            output.append(f"width:{width_pt:.3f}pt")
            seen_width = True
        elif key == "height":
            output.append(f"height:{height_pt:.3f}pt")
            seen_height = True
        else:
            output.append(field)
    if not seen_width:
        output.append(f"width:{width_pt:.3f}pt")
    if not seen_height:
        output.append(f"height:{height_pt:.3f}pt")
    return ";".join(output)


def cache_key(mtef: bytes) -> str:
    digest = hashlib.sha256()
    digest.update(CACHE_VERSION.encode("ascii"))
    digest.update(b"\0")
    digest.update(mtef)
    return digest.hexdigest()


def normalize_placeable_wmf_mapping(data: bytes) -> bytes:
    """Supply the logical window omitted by MathType's placeable WMF export.

    Word's PDF renderer needs explicit WMF window coordinates as well as the
    Aldus bounding box. Preserve all native drawing records and any existing
    mapping; only add missing SETWINDOWORG/SETWINDOWEXT records.
    """
    def invalid(reason: str) -> ValueError:
        return ValueError(f"Invalid placeable WMF: {reason}")

    placeable_size = 22
    metafile_header_size = 18
    records_start = placeable_size + metafile_header_size
    if len(data) < records_start:
        raise invalid("truncated placeable or metafile header")
    key, _, left, top, right, bottom, units, reserved, checksum = struct.unpack_from(
        "<IHhhhhHIH", data,
    )
    if key != 0x9AC6CDD7:
        raise invalid("missing Aldus placeable signature")
    expected_checksum = 0
    for word in struct.unpack_from("<10H", data):
        expected_checksum ^= word
    if checksum != expected_checksum:
        raise invalid("Aldus header checksum mismatch")
    if reserved != 0 or units == 0 or right <= left or bottom <= top:
        raise invalid("invalid Aldus bounding box, units, or reserved field")

    file_type, header_words, version, file_words, _, max_record_words, parameters = struct.unpack_from(
        "<HHHIHIH", data, placeable_size,
    )
    if file_type not in (1, 2) or header_words != 9 or version not in (0x100, 0x300) or parameters != 0:
        raise invalid("unsupported metafile header")
    if file_words * 2 != len(data) - placeable_size:
        raise invalid("metafile size does not match payload")

    has_origin = has_extent = has_eof = False
    offset = records_start
    while offset < len(data):
        if len(data) - offset < 6:
            raise invalid(f"truncated record header at byte {offset}")
        record_words, function = struct.unpack_from("<IH", data, offset)
        if record_words < 3 or record_words * 2 > len(data) - offset:
            raise invalid(f"invalid or truncated record at byte {offset}")
        if record_words > max_record_words:
            raise invalid("record exceeds metafile maximum record size")
        if function in (0x020B, 0x020C):
            if record_words != 5:
                raise invalid("invalid window mapping record size")
            if function == 0x020B:
                has_origin = True
            else:
                extent_y, extent_x = struct.unpack_from("<hh", data, offset + 6)
                if extent_x == 0 or extent_y == 0:
                    raise invalid("zero window extent")
                has_extent = True
        offset += record_words * 2
        if function == 0:
            if record_words != 3 or offset != len(data):
                raise invalid("invalid EOF record or trailing records")
            has_eof = True
    if not has_eof:
        raise invalid("missing EOF record")
    if has_origin and has_extent:
        return data

    mapping = bytearray()
    if not has_origin:
        mapping.extend(struct.pack("<IHhh", 5, 0x020B, top, left))
    if not has_extent:
        width, height = right - left, bottom - top
        if width > 32767 or height > 32767:
            raise invalid("bounding box exceeds signed window extent range")
        mapping.extend(struct.pack("<IHhh", 5, 0x020C, height, width))
    output = bytearray(data[:records_start])
    struct.pack_into("<I", output, placeable_size + 6, file_words + len(mapping) // 2)
    struct.pack_into("<I", output, placeable_size + 12, max(max_record_words, 5))
    output.extend(mapping)
    output.extend(data[records_start:])
    return bytes(output)


def read_cached_render(cache_root: Path, key: str, image_path: Path):
    cache_path = cache_root / key[:2] / f"{key}.mtcache"
    if not cache_path.is_file():
        return None
    try:
        payload = cache_path.read_bytes()
        if len(payload) <= CACHE_HEADER.size:
            return None
        magic, width_32, height_32, baseline_32 = CACHE_HEADER.unpack_from(payload)
        if magic != CACHE_MAGIC:
            return None
        image_path.write_bytes(normalize_placeable_wmf_mapping(payload[CACHE_HEADER.size:]))
        return width_32, height_32, baseline_32
    except (OSError, ValueError, struct.error):
        return None


def write_cached_render(cache_root: Path, key: str, image_path: Path, dimensions) -> None:
    image_data = normalize_placeable_wmf_mapping(image_path.read_bytes())
    image_path.write_bytes(image_data)
    bucket = cache_root / key[:2]
    bucket.mkdir(parents=True, exist_ok=True)
    cache_path = bucket / f"{key}.mtcache"
    temporary_path = bucket / f"{key}.{os.getpid()}.tmp"
    payload = CACHE_HEADER.pack(CACHE_MAGIC, *dimensions) + image_data
    temporary_path.write_bytes(payload)
    os.replace(temporary_path, cache_path)


def main(argv: list[str] | None = None) -> None:
    global _PERSISTENT_DLL, _PERSISTENT_CONNECTED
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--fallback-omml",
        type=Path,
        help="DOCX OMML gốc; công thức native lỗi sẽ được phục hồi riêng từ đây",
    )
    args = parser.parse_args(argv)
    source = args.input.resolve()
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    cache_root = Path(
        os.getenv(
            "MATHTYPE_FORMULA_CACHE_PATH",
            str(output.parent / ".mathtype-formula-cache"),
        )
    ).resolve()

    dll_path = os.getenv(
        "MATHTYPE_MT6_DLL",
        r"C:\Program Files (x86)\MathType\System\64\MT6.dll",
    )
    persistent = os.getenv("MATHTYPE_PERSISTENT_NATIVE", "0").strip().lower() in {"1", "true", "yes"}
    dll = _PERSISTENT_DLL if persistent and _PERSISTENT_DLL is not None else ctypes.WinDLL(dll_path)
    if persistent:
        _PERSISTENT_DLL = dll
    dll.MTAPIConnect.argtypes = [ctypes.c_int16, ctypes.c_int16]
    dll.MTAPIConnect.restype = ctypes.c_int32
    dll.MTAPIDisconnect.restype = ctypes.c_int32
    dll.MTXFormReset.restype = ctypes.c_int32
    dll.MTXFormSetPrefs.argtypes = [ctypes.c_int16, ctypes.c_char_p]
    dll.MTXFormSetPrefs.restype = ctypes.c_int32
    dll.MTXFormEqn.argtypes = [
        ctypes.c_int16, ctypes.c_int16, ctypes.c_void_p, ctypes.c_int32,
        ctypes.c_int16, ctypes.c_int16, ctypes.c_void_p, ctypes.c_int32,
        ctypes.c_char_p, ctypes.c_void_p,
    ]
    dll.MTXFormEqn.restype = ctypes.c_int32
    dll.MTGetLastDimension.argtypes = [ctypes.c_int16]
    dll.MTGetLastDimension.restype = ctypes.c_int32

    started = time.perf_counter()
    rendered = 0
    skipped = []
    with tempfile.TemporaryDirectory(prefix="mathtype-docx-") as temp_name:
        root = Path(temp_name)
        with zipfile.ZipFile(source) as archive:
            archive.extractall(root)

        rels_path = root / "word" / "_rels" / "document.xml.rels"
        doc_path = root / "word" / "document.xml"
        rels_tree = etree.parse(str(rels_path))
        relationships = {
            element.get("Id"): element.get("Target")
            for element in rels_tree.xpath("//pr:Relationship", namespaces=NS)
        }
        parser_xml = etree.XMLParser(remove_blank_text=False, huge_tree=True)
        doc_tree = etree.parse(str(doc_path), parser_xml)
        objects = doc_tree.xpath("//w:object[o:OLEObject and v:shape/v:imagedata]", namespaces=NS)
        fallback_nodes = []
        if args.fallback_omml:
            with zipfile.ZipFile(args.fallback_omml.resolve()) as fallback_archive:
                fallback_xml = fallback_archive.read("word/document.xml")
            fallback_tree = etree.fromstring(fallback_xml, parser_xml)
            fallback_nodes = fallback_tree.xpath(
                "//m:oMathPara | //m:oMath[not(ancestor::m:oMathPara)]",
                namespaces=NS,
            )
        fallback_slots = fallback_slot_indices(doc_tree, objects, len(fallback_nodes)) if args.fallback_omml else []
        font_availability = {}

        if not (persistent and _PERSISTENT_CONNECTED):
            connect_option = int(os.getenv("MATHTYPE_CONNECT_OPTION", "0"))
            if connect_option not in (0, 1):
                raise RuntimeError("MATHTYPE_CONNECT_OPTION chỉ nhận 0 hoặc 1")
            connect = dll.MTAPIConnect(connect_option, 30)
            if connect != 0:
                raise RuntimeError(f"MTAPIConnect failed: {connect}")
            if persistent:
                _PERSISTENT_CONNECTED = True
        try:
            if dll.MTXFormReset() != 0 or dll.MTXFormSetPrefs(MTXFM_PREF_MTDEFAULT, None) != 0:
                raise RuntimeError("Could not select MathType default preferences")
            for index, obj in enumerate(objects, 1):
                ole_node = obj.xpath("./o:OLEObject", namespaces=NS)[0]
                image_node = obj.xpath("./v:shape/v:imagedata", namespaces=NS)[0]
                shape = obj.xpath("./v:shape", namespaces=NS)[0]
                ole_target = relationships[ole_node.get(f"{{{NS['r']}}}id")]
                image_target = relationships[image_node.get(f"{{{NS['r']}}}id")]
                ole_path = target_path(root / "word", ole_target)
                image_path = target_path(root / "word", image_target)
                mtef = extract_mtef(ole_path)
                missing_fonts = []
                for family in ("VNI-Times", "VNI Times"):
                    if re.search(rb"\x11[\x01-\xfe]" + re.escape(family.encode("ascii")) + rb"\x00", mtef):
                        if family not in font_availability:
                            font_availability[family] = is_font_available(family)
                        if not font_availability[family]:
                            missing_fonts.append(family)
                if missing_fonts:
                    restore_omml_fallback(obj, fallback_nodes, fallback_slots[index - 1] if fallback_slots else 0,
                                          index, "Required font is not installed: " + ", ".join(missing_fonts), skipped)
                    continue
                image_path.parent.mkdir(parents=True, exist_ok=True)
                key = cache_key(mtef)
                cached_dimensions = read_cached_render(cache_root, key, image_path)
                if cached_dimensions is None:
                    if _set_equation_preferences(dll, mtef) != 0:
                        restore_omml_fallback(obj, fallback_nodes, fallback_slots[index - 1] if fallback_slots else 0,
                                              index, "Could not select equation rendering preferences", skipped)
                        continue
                    src_buffer = ctypes.create_string_buffer(mtef)
                    # SDK cũ có ABI MTAPI_DIMS khác nhau giữa bộ header. Cấp
                    # buffer dư để DLL ghi an toàn, nhưng đọc kích thước qua
                    # MTGetLastDimension thay vì diễn giải layout của struct.
                    dimensions_buffer = ctypes.create_string_buffer(64)
                    try:
                        status = dll.MTXFormEqn(
                            MTXFM_LOCAL, MTXFM_MTEF, ctypes.cast(src_buffer, ctypes.c_void_p), len(mtef),
                            MTXFM_FILE, MTXFM_PICT, None, 0,
                            str(image_path).encode("mbcs"), ctypes.cast(dimensions_buffer, ctypes.c_void_p),
                        )
                    except OSError as exc:
                        status = -1
                        # Access violation thường có nghĩa MathType Server đã chết.
                        # Lượt hiện tại fallback về OMML; lượt kế tiếp phải kết nối lại.
                        if persistent:
                            _PERSISTENT_CONNECTED = False
                        skipped.append({"index": index, "reason": f"native error: {exc}"})
                    if status != 0 or not image_path.exists():
                        restore_omml_fallback(obj, fallback_nodes, fallback_slots[index - 1] if fallback_slots else 0,
                                              index, f"render status={status}", skipped)
                        continue
                    width_32 = dll.MTGetLastDimension(1)
                    height_32 = dll.MTGetLastDimension(2)
                    baseline_32 = dll.MTGetLastDimension(3)
                    write_cached_render(
                        cache_root, key, image_path,
                        (width_32, height_32, baseline_32),
                    )
                else:
                    width_32, height_32, baseline_32 = cached_dimensions
                width_pt = width_32 / 32.0
                height_pt = height_32 / 32.0
                shape.set("style", set_style_size(shape.get("style", ""), width_pt, height_pt))
                obj.set(f"{{{NS['w']}}}dxaOrig", str(round(width_pt * 20)))
                obj.set(f"{{{NS['w']}}}dyaOrig", str(round(height_pt * 20)))

                run = obj.getparent()
                while run is not None and run.tag != f"{{{NS['w']}}}r":
                    run = run.getparent()
                if run is not None:
                    run_props = run.find(f"{{{NS['w']}}}rPr")
                    if run_props is None:
                        run_props = etree.Element(f"{{{NS['w']}}}rPr")
                        run.insert(0, run_props)
                    position = run_props.find(f"{{{NS['w']}}}position")
                    if position is None:
                        position = etree.SubElement(run_props, f"{{{NS['w']}}}position")
                    position.set(f"{{{NS['w']}}}val", str(round(-baseline_32 / 16.0)))

                rendered += 1
                if index == 1 or index % 50 == 0 or index == len(objects):
                    print(f"Rendered {index}/{len(objects)}", flush=True)
        finally:
            if not persistent:
                try:
                    dll.MTAPIDisconnect()
                except OSError:
                    pass

        doc_tree.write(str(doc_path), encoding="UTF-8", xml_declaration=True, standalone=True)
        temp_docx = output.with_suffix(".building.docx")
        temp_docx.unlink(missing_ok=True)
        with zipfile.ZipFile(temp_docx, "w", zipfile.ZIP_DEFLATED) as archive:
            for file_path in root.rglob("*"):
                if file_path.is_file():
                    archive.write(file_path, file_path.relative_to(root).as_posix())
        os.replace(temp_docx, output)

    with zipfile.ZipFile(output) as check:
        bad = check.testzip()
        if bad:
            raise RuntimeError(f"Corrupt DOCX entry: {bad}")
    elapsed = time.perf_counter() - started
    print(f"DONE formulas={rendered} skipped={skipped} seconds={elapsed:.2f} output={output} bytes={output.stat().st_size}")


if __name__ == "__main__":
    main()
