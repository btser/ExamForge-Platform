"""Mocked regressions for per-equation MathType preference selection; no SDK calls."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock, call


ROOT = Path(__file__).resolve().parents[3]
MODULE_PATH = ROOT / "services/mathtype-export-worker/native/export_docx_factory.py"
spec = importlib.util.spec_from_file_location("equation_size_preferences_test", MODULE_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Cannot load module at {MODULE_PATH}")
factory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(factory)


def pack_nibbles(values: list[int]) -> bytes:
    return bytes(
        ((values[index] << 4) | (values[index + 1] if index + 1 < len(values) else 0))
        for index in range(0, len(values), 2)
    )


def mtef_with_full_points(points: str, *, future_record: bool = False) -> bytes:
    size_array = [2, *[int(char) for char in points], 15]
    # Keep later EQN_PREFS dimensions representative of native script ratios.
    size_array += [4, 5, 8, 15, 4, 4, 2, 15]
    records = bytearray()
    if future_record:
        records.extend(b"\x66\x03abc")
    records.extend(b"\x12\x00\x03")
    records.extend(pack_nibbles(size_array))
    return b"\x05\x01\x00\x07\x0bDSMT4\x00\x01" + bytes(records)


class EquationSizePreferenceTests(unittest.TestCase):
    def test_preference_selection_tracks_each_equation_and_fails_safe_on_bad_headers(self):
        sized_10 = mtef_with_full_points("10", future_record=True)
        default_12 = mtef_with_full_points("12")
        sized_11 = mtef_with_full_points("11")

        self.assertEqual(factory._equation_preference_mode(sized_10), factory.MTXFM_PREF_EXISTING)
        self.assertEqual(factory._equation_preference_mode(default_12), factory.MTXFM_PREF_MTDEFAULT)
        self.assertEqual(factory._equation_preference_mode(sized_11), factory.MTXFM_PREF_EXISTING)

        dll = Mock()
        dll.MTXFormSetPrefs.side_effect = [0, 0, -7]
        statuses = [
            factory._set_equation_preferences(dll, sized_10),
            factory._set_equation_preferences(dll, default_12),
            factory._set_equation_preferences(dll, sized_11),
        ]
        self.assertEqual(statuses, [0, 0, -7], "native API failure must propagate to fallback handling")
        self.assertEqual(dll.MTXFormSetPrefs.call_args_list, [
            call(factory.MTXFM_PREF_EXISTING, None),
            call(factory.MTXFM_PREF_MTDEFAULT, None),
            call(factory.MTXFM_PREF_EXISTING, None),
        ])

        malformed = (
            b"",
            b"\x04\x01\x00\x07\x0bDSMT4\x00\x01",
            b"\x05\x01\x00\x07\x0bDSMT4\x00\x01\x12\x00\x00",
            b"\x05\x01\x00\x07\x0bDSMT4\x00\x01\x12\x00\x08\xff",
            b"\x05\x01\x00\x07\x0bDSMT4\x00\x01\x66\xffx",
        )
        for bad in malformed:
            with self.subTest(mtef=bad):
                self.assertEqual(
                    factory._equation_preference_mode(bad),
                    factory.MTXFM_PREF_MTDEFAULT,
                    "malformed, unsupported, or truncated MTEF must use default preferences",
                )


if __name__ == "__main__":
    unittest.main()
