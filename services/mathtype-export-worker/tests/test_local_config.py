"""Tests for loading the MathType worker's local configuration.

These tests only exercise dotenv parsing and path resolution. They never start
the HTTP worker or launch Java, MathType, Word, or any native process.
"""

from __future__ import annotations

import importlib.util
from contextlib import chdir
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3]
SERVICE_ROOT = ROOT / "services" / "mathtype-export-worker"


def load_worker_module():
    """Import worker.py without allowing a developer .env to alter test env."""
    service_path = str(SERVICE_ROOT)
    spec = importlib.util.spec_from_file_location(
        "local_config_test_worker", SERVICE_ROOT / "worker.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load MathType worker module")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, {}, clear=True), patch.object(
        sys, "path", [service_path, *sys.path]
    ):
        spec.loader.exec_module(module)
    return module


worker = load_worker_module()


class LocalWorkerConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.environment = patch.dict(os.environ, {}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_missing_file_is_harmless(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.env"
            worker._load_local_config(missing)
        self.assertNotIn("MATHTYPE_EXE", os.environ)

    def test_reads_unquoted_windows_paths_with_spaces_and_backslashes(self):
        content = (
            r"MATHTYPE_EXE=E:\Data\MathType 7\MathType.exe" + "\n"
            + r"MATHTYPE_MT6_DLL=E:\Data\MathType 7\System\64\MT6.dll" + "\n"
            + r"JAVA_COMMAND=E:\Data\JDK 25\bin\java.exe" + "\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text(content, encoding="utf-8")
            worker._load_local_config(env_file)

        self.assertEqual(os.environ["MATHTYPE_EXE"], r"E:\Data\MathType 7\MathType.exe")
        self.assertEqual(
            os.environ["MATHTYPE_MT6_DLL"],
            r"E:\Data\MathType 7\System\64\MT6.dll",
        )
        self.assertEqual(os.environ["JAVA_COMMAND"], r"E:\Data\JDK 25\bin\java.exe")

    def test_existing_process_environment_takes_priority(self):
        os.environ["MATHTYPE_EXE"] = r"F:\Existing\MathType.exe"
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text(
                "MATHTYPE_EXE=E:\\Data\\MathType\\MathType.exe\n"
                "MATHTYPE_MT6_DLL=E:\\Data\\MathType\\MT6.dll\n",
                encoding="utf-8",
            )
            worker._load_local_config(env_file)

        self.assertEqual(os.environ["MATHTYPE_EXE"], r"F:\Existing\MathType.exe")
        self.assertEqual(
            os.environ["MATHTYPE_MT6_DLL"], r"E:\Data\MathType\MT6.dll"
        )

    def test_utf8_bom_is_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text(
                "MATHTYPE_EXE=E:\\Data\\MathType\\MathType.exe\n",
                encoding="utf-8-sig",
            )
            worker._load_local_config(env_file)

        self.assertEqual(
            os.environ["MATHTYPE_EXE"], r"E:\Data\MathType\MathType.exe"
        )

    def test_default_config_path_is_service_relative_not_current_directory(self):
        loader = getattr(worker, "load_dotenv", None)
        self.assertIsNotNone(loader, "worker module should expose dotenv loader")
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(worker, "load_dotenv") as load_dotenv:
                with chdir(directory):
                    worker._load_local_config()

        self.assertEqual(load_dotenv.call_count, 1)
        args, kwargs = load_dotenv.call_args
        configured_path = kwargs.get("dotenv_path")
        if configured_path is None:
            self.assertTrue(args, "dotenv loader was not given a config path")
            configured_path = args[0]
        configured_path = Path(configured_path)
        self.assertTrue(configured_path.is_absolute())
        self.assertEqual(
            configured_path,
            (SERVICE_ROOT / "config" / ".env").resolve(),
        )


if __name__ == "__main__":
    unittest.main()
