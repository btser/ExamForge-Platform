"""Configuration tests for default single-arrow MTEF output.

These tests import helper modules only. They do not start the worker or invoke
Java, MathType, Word, or native rendering.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load module at {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


worker = load_module("arrow_default_worker", ROOT / "services/mathtype-export-worker/worker.py")
backend = load_module(
    "arrow_default_backend",
    ROOT / "backend/src/engine/doctree/write/docx_math_mathtype.py",
)


class SingleArrowDefaultConfigTests(unittest.TestCase):
    def test_worker_does_not_inject_obsolete_experimental_property(self):
        for value in (None, "1", "true", "yes", "0", ""):
            environment = {} if value is None else {"MATHTYPE_EXPERIMENTAL_SINGLE_ARROWS": value}
            with self.subTest(value=value), patch.dict(
                os.environ, environment, clear=True
            ):
                command = worker._default_converter_command()
                self.assertNotIn("-Dpaperword.experimental.singleArrows=true", command)

    def test_backend_cache_is_independent_of_obsolete_experimental_flag(self):
        args = (b"same docx", [r"\xrightarrow{t_A>t_B}"])
        keys = []
        for value in (None, "1", "true", "yes", "0", ""):
            environment = {} if value is None else {"MATHTYPE_EXPERIMENTAL_SINGLE_ARROWS": value}
            with self.subTest(value=value), patch.dict(os.environ, environment, clear=True):
                keys.append(backend._document_cache_key(*args))
        self.assertTrue(all(key == keys[0] for key in keys))

    def test_backend_cache_version_invalidates_v9_arrow_documents(self):
        import hashlib
        import json

        docx, formulas = b"same docx", [r"\xrightarrow{t_A>t_B}"]
        legacy = hashlib.sha256()
        legacy.update(b"mathtype-docx-provider-v9-null-arrow-slots\0")
        legacy.update(b"tm-arrow\0")
        legacy.update(docx)
        legacy.update(json.dumps(formulas, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertNotEqual(backend._document_cache_key(docx, formulas), legacy.hexdigest())


if __name__ == "__main__":
    unittest.main()
