from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rag.build_bm25s import build_index, index_writer


class IndexWriterTests(unittest.TestCase):
    def test_independent_process_cannot_enter_active_writer(self):
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory) / "index"
            script = r'''
import sys
from pathlib import Path
from rag.build_bm25s import index_writer
try:
    with index_writer(Path(sys.argv[1])):
        print("entered")
except ValueError as error:
    print("locked" if "writer lock exists" in str(error) else "unexpected")
'''
            with index_writer(output_dir):
                result = subprocess.run(
                    [sys.executable, "-c", script, str(output_dir)],
                    text=True,
                    capture_output=True,
                    check=False,
                    timeout=15,
                    env=os.environ.copy(),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), "locked")

    def test_competing_build_does_not_remove_existing_output_or_staging(self):
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory) / "index"
            staging_dir = output_dir.with_name("index.building")
            previous_dir = output_dir.with_name("index.previous")
            output_dir.mkdir()
            staging_dir.mkdir()
            previous_dir.mkdir()
            (output_dir / "published.txt").write_text("old output", encoding="utf-8")
            (staging_dir / "partial.txt").write_text("partial build", encoding="utf-8")
            (previous_dir / "backup.txt").write_text("prior backup", encoding="utf-8")

            with index_writer(output_dir):
                with patch("rag.build_bm25s._build_index_locked") as build_locked:
                    with self.assertRaisesRegex(ValueError, "writer lock exists"):
                        build_index([], output_dir)
                build_locked.assert_not_called()

            self.assertEqual((output_dir / "published.txt").read_text(encoding="utf-8"), "old output")
            self.assertEqual((staging_dir / "partial.txt").read_text(encoding="utf-8"), "partial build")
            self.assertEqual((previous_dir / "backup.txt").read_text(encoding="utf-8"), "prior backup")

    def test_lock_is_released_after_normal_and_exceptional_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory) / "index"
            lock_path = output_dir.with_name("index.writer.lock")

            with index_writer(output_dir):
                self.assertTrue(lock_path.is_file())
            self.assertFalse(lock_path.exists())

            with self.assertRaisesRegex(RuntimeError, "simulated builder failure"):
                with index_writer(output_dir):
                    self.assertTrue(lock_path.is_file())
                    raise RuntimeError("simulated builder failure")
            self.assertFalse(lock_path.exists())

            with index_writer(output_dir):
                self.assertTrue(lock_path.is_file())

    def test_interrupted_stale_lock_is_preserved_for_manual_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory) / "index"
            lock_path = output_dir.with_name("index.writer.lock")
            lock_path.write_text('{"pid": 99999999}', encoding="utf-8")
            original = lock_path.read_bytes()

            with self.assertRaisesRegex(ValueError, "manually removing"):
                with index_writer(output_dir):
                    self.fail("a stale lock must not be acquired automatically")

            self.assertEqual(lock_path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
