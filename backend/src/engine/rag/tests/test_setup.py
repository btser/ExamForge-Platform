from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from rag import setup
from rag.embedding import DEFAULT_MODEL, DEFAULT_MODEL_CACHE


def clean_report(model_id, cache_dir, revision=None, check_db=False):
    return {
        "dependencies": {
            "sentence-transformers": "3.4.0", "transformers": "4.51.0",
            "huggingface-hub": "0.30.0", "pgvector": "0.3.6", "psycopg": "3.2.0",
        },
        "versions_compatible": True,
        "model": {"id": model_id, "revision": revision, "cache_dir": str(cache_dir), "cached": True},
        "database": {"configured": False, "checked": bool(check_db), "pgvector_installed": bool(check_db)},
    }


class SetupCommandTests(unittest.TestCase):
    def test_no_flags_runs_local_check_only(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            cache = Path(directory) / "models"
            check = MagicMock(side_effect=lambda model, path, revision, check_db: clean_report(model, path, revision, check_db))
            with (
                patch("dotenv.load_dotenv"),
                patch.object(setup, "check_environment", check),
                patch.object(setup, "download_model", side_effect=AssertionError("download must be explicit")) as download,
                patch.object(setup, "apply_migrations", side_effect=AssertionError("migration must be explicit")) as migrate,
                patch.object(setup, "DEFAULT_MODEL_CACHE", cache),
                contextlib.redirect_stdout(output),
            ):
                code = setup.main([])

        self.assertEqual(code, 0)
        check.assert_called_once_with(DEFAULT_MODEL, cache.resolve(), None, check_db=False)
        download.assert_not_called()
        migrate.assert_not_called()
        report = __import__("json").loads(output.getvalue())
        self.assertEqual(report["actions"], [])

    def test_check_db_is_read_only_flag_and_does_not_migrate(self):
        output = io.StringIO()
        with patch.dict(os.environ, {}, clear=True):
            check = MagicMock(side_effect=lambda model, path, revision, check_db: clean_report(model, path, revision, check_db))
            with (
                patch("dotenv.load_dotenv"),
                patch.object(setup, "check_environment", check),
                patch.object(setup, "apply_migrations", side_effect=AssertionError("--check-db is not --migrate")) as migrate,
                patch.object(setup, "download_model", side_effect=AssertionError("--check-db cannot download")) as download,
                contextlib.redirect_stdout(output),
            ):
                code = setup.main(["--check-db"])

        self.assertEqual(code, 0)
        self.assertTrue(check.call_args.kwargs["check_db"])
        migrate.assert_not_called()
        download.assert_not_called()

    def test_explicit_download_and_migrate_flags_call_only_requested_actions(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            cache = Path(directory) / "hf-cache"
            download = MagicMock(return_value=str(cache / "snapshot"))
            migrate = MagicMock()
            check = MagicMock(side_effect=lambda model, path, revision, check_db: clean_report(model, path, revision, check_db))
            argv = ["--download-model", "--migrate", "--model", "Qwen/Qwen3-Embedding-0.6B",
                    "--revision", "fixed-revision", "--cache-dir", str(cache)]
            with (
                patch("dotenv.load_dotenv"),
                patch.object(setup, "download_model", download),
                patch.object(setup, "apply_migrations", migrate),
                patch.object(setup, "check_environment", check),
                contextlib.redirect_stdout(output),
            ):
                code = setup.main(argv)

        self.assertEqual(code, 0)
        download.assert_called_once_with("Qwen/Qwen3-Embedding-0.6B", cache.resolve(), "fixed-revision")
        migrate.assert_called_once_with()
        check.assert_called_once_with("Qwen/Qwen3-Embedding-0.6B", cache.resolve(), "fixed-revision", check_db=False)
        report = __import__("json").loads(output.getvalue())
        self.assertEqual([action["action"] for action in report["actions"]], ["download_model", "migrate"])

    def test_check_environment_is_local_and_never_connects_or_downloads(self):
        packages = {
            "sentence-transformers": "3.4.0", "transformers": "4.51.0",
            "huggingface-hub": "0.30.0", "pgvector": "0.3.6", "psycopg": "3.2.0",
        }
        metadata = MagicMock(side_effect=lambda package: packages[package])
        local_cache_probe = MagicMock(return_value=None)
        hub = types.ModuleType("huggingface_hub")
        hub.try_to_load_from_cache = local_cache_probe
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            with (
                patch.object(setup.importlib.metadata, "version", metadata),
                patch.dict(sys.modules, {"huggingface_hub": hub}),
                patch.object(setup, "download_model", side_effect=AssertionError("must not download")) as download,
            ):
                report = setup.check_environment(
                    "Qwen/Qwen3-Embedding-0.6B", Path(directory), revision="pin", check_db=False,
                )

        self.assertFalse(report["model"]["cached"])
        self.assertFalse(report["database"]["configured"])
        self.assertFalse(report["database"]["checked"])
        local_cache_probe.assert_called_once_with(
            "Qwen/Qwen3-Embedding-0.6B", "config.json", revision="pin", cache_dir=str(Path(directory)),
        )
        download.assert_not_called()

    def test_model_download_helper_calls_hub_only_when_explicitly_invoked(self):
        snapshot_download = MagicMock(return_value="/cache/snapshot")
        hub = types.ModuleType("huggingface_hub")
        hub.snapshot_download = snapshot_download
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"huggingface_hub": hub}):
            result = setup.download_model("Qwen/Qwen3-Embedding-0.6B", Path(directory), "revision-1")
        self.assertEqual(result, "/cache/snapshot")
        snapshot_download.assert_called_once()
        self.assertEqual(snapshot_download.call_args.kwargs["repo_id"], "Qwen/Qwen3-Embedding-0.6B")
        self.assertEqual(snapshot_download.call_args.kwargs["revision"], "revision-1")
        self.assertEqual(snapshot_download.call_args.kwargs["cache_dir"], directory)

    def test_local_model_path_skips_huggingface_downloader(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"huggingface_hub": None}):
            local = Path(directory) / "already-present"
            local.mkdir()
            result = setup.download_model(str(local), Path(directory) / "cache")
        self.assertEqual(result, str(local.resolve()))

    def test_setup_error_output_does_not_echo_secrets(self):
        output = io.StringIO()
        with patch.dict(os.environ, {}, clear=True):
            with (
                patch("dotenv.load_dotenv"),
                patch.object(setup, "download_model", side_effect=RuntimeError("token=top-secret-value")),
                contextlib.redirect_stdout(output),
            ):
                code = setup.main(["--download-model"])
        self.assertEqual(code, 1)
        self.assertNotIn("top-secret-value", output.getvalue())
        self.assertIn('"error": "RuntimeError"', output.getvalue())

    def test_incompatible_dependency_versions_fail_readiness(self):
        versions = {
            "sentence-transformers": "3.3.1", "transformers": "4.50.3",
            "huggingface-hub": "0.30.0", "pgvector": "0.3.6", "psycopg": "3.2.0",
        }
        local = types.ModuleType("huggingface_hub")
        local.try_to_load_from_cache = MagicMock(return_value=None)
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"huggingface_hub": local}):
            with patch.object(setup.importlib.metadata, "version", side_effect=lambda package: versions[package]):
                report = setup.check_environment("Qwen/Qwen3-Embedding-0.6B", Path(directory))
        self.assertFalse(report["versions_compatible"])

    def test_versions_at_or_above_supported_upper_bounds_fail_readiness(self):
        compatible = {
            "sentence-transformers": "3.4.0", "transformers": "4.51.0",
            "huggingface-hub": "0.30.0", "pgvector": "0.3.6", "psycopg": "3.2.0",
        }
        local = types.ModuleType("huggingface_hub")
        local.try_to_load_from_cache = MagicMock(return_value=None)
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"huggingface_hub": local}):
            for package, version in (
                ("sentence-transformers", "6.0.0"),
                ("transformers", "5.0.0"),
                ("huggingface-hub", "1.0.0"),
            ):
                with self.subTest(package=package, version=version):
                    versions = {**compatible, package: version}
                    with patch.object(setup.importlib.metadata, "version", side_effect=lambda name: versions[name]):
                        report = setup.check_environment("Qwen/Qwen3-Embedding-0.6B", Path(directory))
                    self.assertFalse(report["versions_compatible"])

    def test_empty_and_config_only_model_directories_are_not_cached(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "model"
            model.mkdir()
            self.assertFalse(setup._model_cached(str(model), Path(directory), None))
            (model / "config.json").write_text("{}", encoding="utf-8")
            self.assertFalse(setup._model_cached(str(model), Path(directory), None))

    def test_local_model_is_cached_only_with_config_and_single_weight_file(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "model"
            model.mkdir()
            (model / "config.json").write_text("{}", encoding="utf-8")
            self.assertFalse(setup._model_cached(str(model), Path(directory), None))
            (model / "model.safetensors").write_bytes(b"fixture")
            self.assertTrue(setup._model_cached(str(model), Path(directory), None))

    def test_sharded_local_model_requires_every_indexed_weight_shard(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "model"
            model.mkdir()
            (model / "config.json").write_text("{}", encoding="utf-8")
            index = {"weight_map": {"layer.0": "model-00001.safetensors", "layer.1": "model-00002.safetensors"}}
            (model / "model.safetensors.index.json").write_text(
                __import__("json").dumps(index), encoding="utf-8",
            )
            (model / "model-00001.safetensors").write_bytes(b"shard one")
            self.assertFalse(setup._model_cached(str(model), Path(directory), None))
            (model / "model-00002.safetensors").write_bytes(b"shard two")
            self.assertTrue(setup._model_cached(str(model), Path(directory), None))


if __name__ == "__main__":
    unittest.main()
