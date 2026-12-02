"""Regression tests for MathType WMF viewport mapping repair."""

from __future__ import annotations

import struct
import sys
import tempfile
import unittest
from pathlib import Path


NATIVE_DIR = Path(__file__).resolve().parents[1] / "native"
sys.path.insert(0, str(NATIVE_DIR))
import export_docx_factory as factory  # noqa: E402


PLACEABLE_KEY = 0x9AC6CDD7
META_SETWINDOWORG = 0x020B
META_SETWINDOWEXT = 0x020C
META_EOF = 0x0000


def _record(function: int, parameters: tuple[int, ...] = ()) -> bytes:
    return struct.pack("<IH", 3 + len(parameters), function) + struct.pack(
        f"<{len(parameters)}H", *parameters
    )


def _placeable_header(left: int, top: int, right: int, bottom: int, inch: int = 1440) -> bytes:
    header = struct.pack("<IHhhhhHI", PLACEABLE_KEY, 0, left, top, right, bottom, inch, 0)
    checksum = 0
    for word in struct.unpack("<10H", header):
        checksum ^= word
    return header + struct.pack("<H", checksum)


def _wmf(
    records: list[bytes],
    *,
    bbox: tuple[int, int, int, int] = (10, 20, 110, 70),
    declared_max_record: int | None = None,
) -> bytes:
    stream = b"".join(records)
    max_record = max(struct.unpack_from("<I", item, 0)[0] for item in records)
    if declared_max_record is not None:
        max_record = declared_max_record
    standard_header = struct.pack(
        "<HHHIHIH",
        1,  # memory metafile
        9,  # standard header size in words
        0x0300,
        (18 + len(stream)) // 2,
        0,  # object count
        max_record,
        0,  # number of parameters in the last record
    )
    return _placeable_header(*bbox) + standard_header + stream


def _records(data: bytes) -> list[tuple[int, tuple[int, ...], bytes]]:
    position = 40  # 22-byte placeable header + 18-byte METAHEADER
    result = []
    while position < len(data):
        size_words, function = struct.unpack_from("<IH", data, position)
        size_bytes = size_words * 2
        raw = data[position : position + size_bytes]
        count = size_words - 3
        params = struct.unpack_from(f"<{count}H", raw, 6) if count else ()
        result.append((function, params, raw))
        position += size_bytes
        if function == META_EOF:
            break
    return result


class PlaceableWmfMappingTests(unittest.TestCase):
    def setUp(self) -> None:
        # A regular WMF record with one payload word (size 4), followed by EOF.
        # The first record's exact bytes must survive insertion unchanged.
        self.glyph_record = _record(0x0102, (0x1234,))
        self.source = _wmf([self.glyph_record, _record(META_EOF)])

    def test_inserts_origin_and_extent_from_nonzero_bbox_and_repairs_header(self) -> None:
        normalized = factory.normalize_placeable_wmf_mapping(self.source)

        left, top, right, bottom = struct.unpack_from("<hhhh", normalized, 6)
        self.assertEqual((left, top, right, bottom), (10, 20, 110, 70))
        records = _records(normalized)
        self.assertEqual([item[0] for item in records[:2]], [META_SETWINDOWORG, META_SETWINDOWEXT])
        # WMF stores mapping parameters as y,x (top,left and height,width).
        self.assertEqual(records[0][1], (20, 10))
        self.assertEqual(records[1][1], (50, 100))
        self.assertEqual(records[2][2], self.glyph_record)

        declared_words = struct.unpack_from("<I", normalized, 28)[0]
        max_record_words = struct.unpack_from("<I", normalized, 34)[0]
        self.assertEqual(declared_words, (len(normalized) - 22) // 2)
        self.assertEqual(declared_words, 9 + sum(len(record[2]) // 2 for record in records))
        self.assertEqual(max_record_words, 5)
        self.assertEqual(len(records[0][2]) // 2, 5)
        self.assertEqual(len(records[1][2]) // 2, 5)

    def test_normalization_is_idempotent_and_inserts_only_one_pair(self) -> None:
        once = factory.normalize_placeable_wmf_mapping(self.source)
        twice = factory.normalize_placeable_wmf_mapping(once)
        functions = [item[0] for item in _records(twice)]

        self.assertEqual(twice, once)
        self.assertEqual(functions.count(META_SETWINDOWORG), 1)
        self.assertEqual(functions.count(META_SETWINDOWEXT), 1)

    def test_existing_mapping_is_preserved_byte_for_byte(self) -> None:
        source = _wmf([
            _record(META_SETWINDOWORG, (20, 10)),
            _record(META_SETWINDOWEXT, (50, 100)),
            self.glyph_record,
            _record(META_EOF),
        ])

        self.assertEqual(factory.normalize_placeable_wmf_mapping(source), source)

    def test_partial_mapping_is_preserved_and_only_missing_record_is_inserted(self) -> None:
        existing_origin = _record(META_SETWINDOWORG, (0x7788, 0x5566))
        source = _wmf([existing_origin, self.glyph_record, _record(META_EOF)])

        normalized = factory.normalize_placeable_wmf_mapping(source)
        records = _records(normalized)

        origins = [item for item in records if item[0] == META_SETWINDOWORG]
        extents = [item for item in records if item[0] == META_SETWINDOWEXT]
        self.assertEqual(len(origins), 1)
        self.assertEqual(origins[0][2], existing_origin)
        self.assertEqual(len(extents), 1)
        self.assertEqual(extents[0][1], (50, 100))
        self.assertEqual(records[-2][2], self.glyph_record)

    def test_truncated_invalid_placeable_and_record_data_raise_value_error(self) -> None:
        invalid_signature = bytearray(self.source)
        invalid_signature[0] ^= 0x01
        invalid_checksum = bytearray(self.source)
        invalid_checksum[20] ^= 0x01
        truncated_record = self.source[:-1]
        short_record = _wmf([struct.pack("<IH", 2, 0x7FFF), _record(META_EOF)])
        missing_eof = _wmf([self.glyph_record])
        bad_bbox = _wmf([self.glyph_record, _record(META_EOF)], bbox=(10, 20, 10, 70))

        for bad_data in (
            b"\x00" * 21,
            bytes(invalid_signature),
            bytes(invalid_checksum),
            truncated_record,
            short_record,
            missing_eof,
            bad_bbox,
        ):
            with self.subTest(length=len(bad_data), prefix=bad_data[:8].hex()):
                with self.assertRaisesRegex(ValueError, "Invalid placeable WMF"):
                    factory.normalize_placeable_wmf_mapping(bad_data)


class WmfRenderCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.raw_wmf = _wmf([_record(0x0102, (0x4321,)), _record(META_EOF)])
        self.normalized = factory.normalize_placeable_wmf_mapping(self.raw_wmf)
        self.dimensions = (320, 160, 24)
        self.key = "ab" * 32

    def test_cache_read_normalizes_image_without_changing_dimensions_or_cache_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            cache_root = Path(temp) / "cache"
            bucket = cache_root / self.key[:2]
            bucket.mkdir(parents=True)
            cache_path = bucket / f"{self.key}.mtcache"
            cache_path.write_bytes(factory.CACHE_HEADER.pack(factory.CACHE_MAGIC, *self.dimensions) + self.raw_wmf)
            image_path = Path(temp) / "cached.wmf"
            original_cache = cache_path.read_bytes()

            dimensions = factory.read_cached_render(cache_root, self.key, image_path)

            self.assertEqual(dimensions, self.dimensions)
            self.assertEqual(image_path.read_bytes(), self.normalized)
            self.assertEqual(cache_path.read_bytes(), original_cache)

    def test_cache_write_normalizes_both_image_and_cached_payload(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            cache_root = Path(temp) / "cache"
            image_path = Path(temp) / "render.wmf"
            image_path.write_bytes(self.raw_wmf)

            factory.write_cached_render(cache_root, self.key, image_path, self.dimensions)

            cache_path = cache_root / self.key[:2] / f"{self.key}.mtcache"
            self.assertEqual(image_path.read_bytes(), self.normalized)
            self.assertEqual(
                cache_path.read_bytes(),
                factory.CACHE_HEADER.pack(factory.CACHE_MAGIC, *self.dimensions) + self.normalized,
            )

    def test_valid_existing_mapping_is_not_modified_by_cache_write(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            cache_root = Path(temp) / "cache"
            image_path = Path(temp) / "render.wmf"
            image_path.write_bytes(self.normalized)

            factory.write_cached_render(cache_root, self.key, image_path, self.dimensions)

            self.assertEqual(image_path.read_bytes(), self.normalized)
            cache_path = cache_root / self.key[:2] / f"{self.key}.mtcache"
            self.assertEqual(
                cache_path.read_bytes(),
                factory.CACHE_HEADER.pack(factory.CACHE_MAGIC, *self.dimensions) + self.normalized,
            )


if __name__ == "__main__":
    unittest.main()
