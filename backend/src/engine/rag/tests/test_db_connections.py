from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

from rag import db, runtime


class DatabasePoolTests(unittest.TestCase):
    def setUp(self):
        self.saved = (db._pool, db._pool_dsn, db._pool_enabled,
                      db._pool_shutdown, db._pool_settings)
        if db._pool is not None:
            db.close_database_pool()
        db._pool = None
        db._pool_dsn = None
        db._pool_enabled = False
        db._pool_shutdown = False
        db._pool_settings = None
        self.saved_runtime_module = runtime._database_pool_module
        runtime._database_pool_module = None

    def tearDown(self):
        if db._pool is not None:
            db.close_database_pool()
        (db._pool, db._pool_dsn, db._pool_enabled,
         db._pool_shutdown, db._pool_settings) = self.saved
        runtime._database_pool_module = self.saved_runtime_module

    def test_pool_settings_defaults_and_environment_overrides(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(db.PoolSettings.from_environment(), db.PoolSettings(1, 4, 30, 10))
        with patch.dict(os.environ, {
            "RAG_DB_POOL_MIN_SIZE": "2", "RAG_DB_POOL_MAX_SIZE": "8",
            "RAG_DB_POOL_TIMEOUT": "12.5", "RAG_DB_CONNECT_TIMEOUT": "3",
        }, clear=True):
            self.assertEqual(db.PoolSettings.from_environment(), db.PoolSettings(2, 8, 12.5, 3))

    def test_invalid_pool_settings_are_rejected(self):
        invalid = [
            {"RAG_DB_POOL_MIN_SIZE": "-1"},
            {"RAG_DB_POOL_MIN_SIZE": "5", "RAG_DB_POOL_MAX_SIZE": "4"},
            {"RAG_DB_POOL_MAX_SIZE": "0"},
            {"RAG_DB_POOL_TIMEOUT": "0"},
            {"RAG_DB_POOL_TIMEOUT": "nan"},
            {"RAG_DB_POOL_TIMEOUT": "inf"},
            {"RAG_DB_CONNECT_TIMEOUT": "-2"},
            {"RAG_DB_CONNECT_TIMEOUT": "bad"},
        ]
        for values in invalid:
            with self.subTest(values=values), patch.dict(os.environ, values, clear=True):
                with self.assertRaises(ValueError):
                    db.PoolSettings.from_environment()

    def test_explicit_pool_creation_uses_bounded_timeouts_and_connection_checks(self):
        settings = db.PoolSettings(1, 4, 30, 10.2)
        fake_pool_type = MagicMock()
        fake_pool_type.check_connection = object()
        pool = fake_pool_type.return_value
        pool.open.return_value = None
        with patch("psycopg_pool.ConnectionPool", fake_pool_type):
            result = db._create_database_pool("postgresql://fixture", settings)

        self.assertIs(result, pool)
        kwargs = fake_pool_type.call_args.kwargs
        self.assertEqual(kwargs["min_size"], 1)
        self.assertEqual(kwargs["max_size"], 4)
        self.assertEqual(kwargs["timeout"], 30)
        self.assertEqual(kwargs["reconnect_timeout"], 30)
        self.assertEqual(kwargs["kwargs"]["connect_timeout"], 11)
        self.assertIs(kwargs["check"], fake_pool_type.check_connection)
        pool.open.assert_called_once_with(wait=False)

    def test_startup_is_opt_in_and_does_not_open_pool_eagerly(self):
        with patch.dict(os.environ, {"RAG_ENABLED": "false"}, clear=True):
            with patch("rag.db._create_database_pool") as create_pool:
                self.assertFalse(runtime.start_database_pool())
                create_pool.assert_not_called()
                self.assertIsNone(runtime._database_pool_module)

        with patch.dict(os.environ, {"RAG_ENABLED": "true"}, clear=True):
            with patch("rag.db._create_database_pool") as create_pool:
                self.assertTrue(runtime.start_database_pool())
                self.assertTrue(db._pool_enabled)
                self.assertIsNone(db._pool)
                create_pool.assert_not_called()
                runtime.close_database_pool()

    def test_direct_connection_before_pool_activation_is_context_managed(self):
        connection = MagicMock()
        with patch("rag.db.psycopg.connect", return_value=connection) as connect:
            store = db.PgVectorStore("postgresql://standalone")
            with store.connect() as acquired:
                self.assertIs(acquired, connection.__enter__.return_value)

        connect.assert_called_once_with("postgresql://standalone", row_factory=db.dict_row)
        connection.__exit__.assert_called_once_with(None, None, None)
        self.assertFalse(db._pool_enabled)

    def test_pool_is_lazy_reused_timeout_limited_and_rejects_dsn_switch(self):
        settings = db.PoolSettings(1, 4, 7.5, 10)
        db.enable_database_pool(settings)
        pool = MagicMock()
        connection = MagicMock()
        pool.connection.return_value.__enter__.return_value = connection
        with patch("rag.db._create_database_pool", return_value=pool) as create_pool:
            store = db.PgVectorStore("postgresql://same")
            with store.connect() as first:
                self.assertIs(first, connection)
            with store.connect() as second:
                self.assertIs(second, connection)

            create_pool.assert_called_once_with("postgresql://same", settings)
            self.assertEqual(pool.connection.call_args_list,
                             [unittest.mock.call(timeout=7.5), unittest.mock.call(timeout=7.5)])
            with self.assertRaisesRegex(RuntimeError, "another DSN"):
                db.PgVectorStore("postgresql://different").connect()

        self.assertEqual(pool.connection.return_value.__exit__.call_count, 2)

    def test_failed_lazy_creation_can_retry_without_publishing_bad_pool(self):
        db.enable_database_pool()
        pool = MagicMock()
        with patch("rag.db._create_database_pool", side_effect=[OSError("offline"), pool]) as factory:
            with self.assertRaisesRegex(OSError, "offline"):
                db.PgVectorStore("postgresql://db").connect()
            self.assertIsNone(db._pool)
            with db.PgVectorStore("postgresql://db").connect():
                pass
        self.assertEqual(factory.call_count, 2)
        self.assertIs(db._pool, pool)

    def test_close_is_idempotent_fences_late_workers_and_explicit_restart_is_fresh(self):
        db.enable_database_pool()
        first = MagicMock()
        second = MagicMock()
        with patch("rag.db._create_database_pool", side_effect=[first, second]) as factory:
            with db.PgVectorStore("postgresql://db").connect():
                pass
            db.close_database_pool()
            db.close_database_pool()
            first.close.assert_called_once_with(timeout=30.0)
            self.assertIsNone(db._pool)
            self.assertIsNone(db._pool_dsn)
            self.assertFalse(db._pool_enabled)
            self.assertTrue(db._pool_shutdown)

            with self.assertRaisesRegex(RuntimeError, "shut down"):
                db.PgVectorStore("postgresql://db").connect()
            factory.assert_called_once()

            db.enable_database_pool()
            with db.PgVectorStore("postgresql://db").connect():
                pass
            self.assertEqual(factory.call_count, 2)
            self.assertIs(db._pool, second)

    def test_pool_context_returns_connection_on_success_and_propagates_failure(self):
        db.enable_database_pool()
        pool = MagicMock()
        conn_context = pool.connection.return_value
        connection = conn_context.__enter__.return_value
        with patch("rag.db._create_database_pool", return_value=pool):
            with db.PgVectorStore("postgresql://db").connect() as conn:
                conn.execute("SELECT 1")
            self.assertEqual(conn_context.__exit__.call_args.args, (None, None, None))

            error = RuntimeError("transaction failed")
            with self.assertRaisesRegex(RuntimeError, "transaction failed"):
                with db.PgVectorStore("postgresql://db").connect() as conn:
                    conn.execute("UPDATE fixture")
                    raise error
            args = conn_context.__exit__.call_args.args
            self.assertIs(args[0], RuntimeError)
            self.assertIs(args[1], error)
            self.assertIsNotNone(args[2])
        self.assertGreaterEqual(conn_context.__enter__.call_count, 2)
        self.assertGreaterEqual(conn_context.__exit__.call_count, 2)

    def test_runtime_shutdown_without_prior_start_is_safe(self):
        runtime._database_pool_module = None
        # A missing-module sentinel makes an accidental lazy import fail here.
        with patch.dict(sys.modules, {"rag.db": None}):
            runtime.close_database_pool()
        self.assertIsNone(runtime._database_pool_module)


if __name__ == "__main__":
    unittest.main()
