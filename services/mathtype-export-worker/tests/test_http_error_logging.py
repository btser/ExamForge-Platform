"""Bounded diagnostics for MathType HTTP failures; no server/native apps used."""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import logging
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error


ROOT = Path(__file__).resolve().parents[3]
MODULE_PATH = ROOT / "backend/src/engine/doctree/write/docx_math_mathtype.py"
spec = importlib.util.spec_from_file_location("mathtype_http_error_test", MODULE_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Cannot load module at {MODULE_PATH}")
backend = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backend)


def http_error(body: bytes, status: int = 500) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "http://worker.test/convert",
        status,
        "worker failed",
        hdrs=None,
        fp=io.BytesIO(body),
    )


class MathTypeHttpErrorLoggingTests(unittest.TestCase):
    def call_conversion_with_error(self, body: bytes, *, token: str = ""):
        docx = b"PK\x03\x04mock-omml-docx"
        request_capture: dict[str, bytes] = {}
        error = http_error(body)

        def raise_error(request, timeout=None):
            request_capture["body"] = request.data
            request_capture["authorization"] = request.get_header("Authorization", "").encode()
            raise error

        with tempfile.TemporaryDirectory() as directory:
            temporary = Path(directory)
            with (
                patch.object(backend, "_worker_url", return_value="http://worker.test"),
                patch.object(backend, "_ensure_local_server"),
                patch.object(backend, "_work_root", return_value=temporary / "work"),
                patch.object(backend, "_cache_root", return_value=temporary / "cache"),
                patch.object(backend.urllib.request, "urlopen", side_effect=raise_error),
                patch.dict(
                    "os.environ",
                    {"MATHTYPE_SERVER_TOKEN": token} if token else {},
                    clear=True,
                ),
                self.assertLogs(backend.LOGGER, level=logging.WARNING) as captured,
            ):
                result = backend.convert_docx_formulas(docx, [r"\widehat{BOE}"])

        return docx, result, "\n".join(captured.output), request_capture

    def test_http_500_keeps_structured_diagnostics_and_falls_back_unchanged(self):
        body = json.dumps(
            {"error": "conversion_failed", "message": "Unsupported MathIR node widehat"}
        ).encode()
        docx, result, logs, _ = self.call_conversion_with_error(body)

        self.assertEqual(result, docx)
        self.assertIn("HTTP 500", logs)
        self.assertIn("conversion_failed", logs)
        self.assertIn("Unsupported MathIR node widehat", logs)

    def test_http_error_does_not_log_request_base64_or_auth_token(self):
        docx = b"PK\x03\x04mock-omml-docx"
        token = "test-secret-token-should-not-appear"
        body = json.dumps(
            {"error": "conversion_failed", "message": f"worker rejected token {token}"}
        ).encode()
        _, result, logs, request = self.call_conversion_with_error(body, token=token)

        self.assertEqual(result, docx)
        self.assertIn("Bearer test-secret-token-should-not-appear", request["authorization"].decode())
        self.assertIn(base64.b64encode(docx).decode("ascii"), request["body"].decode("utf-8"))
        self.assertNotIn(token, logs)
        self.assertNotIn(base64.b64encode(docx).decode("ascii"), logs)

    def test_invalid_or_plain_text_body_is_not_logged_raw(self):
        for raw in (
            b'{"error":',
            b"private worker traceback and arbitrary content",
        ):
            with self.subTest(body=raw[:12]):
                docx, result, logs, _ = self.call_conversion_with_error(raw)

                self.assertEqual(result, docx)
                self.assertIn("error body unavailable or not valid JSON", logs)
                self.assertNotIn(raw.decode(), logs)

    def test_oversized_error_body_is_bounded_and_not_logged_raw(self):
        raw = b"x" * (64 * 1024 + 1)
        docx, result, logs, _ = self.call_conversion_with_error(raw)

        self.assertEqual(result, docx)
        self.assertIn("error body exceeds 64 KiB", logs)
        self.assertNotIn(raw.decode(), logs)


if __name__ == "__main__":
    unittest.main()
