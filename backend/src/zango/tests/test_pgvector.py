"""
Unit tests for optional pgvector support (zango.core.pgvector).

No database is needed: connections and the SeparateDatabaseAndState base
class are mocked, and PGVECTOR_ENABLED is set with override_settings.

  a) is_enabled / is_ready       — follow the PGVECTOR_ENABLED setting
  b) ensure_extension            — skip when off, no-op when present,
                                   create when missing, clear error on denial
  c) PgvectorOnly                — state always, database only when on
"""

from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.db import migrations, models
from django.db.migrations.operations import SeparateDatabaseAndState
from django.test import SimpleTestCase, override_settings

from zango.core import pgvector


def _connection(installed=False, create_error=None):
    """A mock DB connection. ``installed`` drives the pg_extension lookup."""
    cursor = mock.MagicMock()
    cursor.fetchone.return_value = (1,) if installed else None
    if create_error is not None:

        def execute(sql, params=None):
            if sql.startswith("CREATE EXTENSION"):
                raise create_error

        cursor.execute.side_effect = execute
    connection = mock.MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    return connection, cursor


def _executed(cursor):
    return [c.args[0] for c in cursor.execute.call_args_list]


# ─── a) is_enabled / is_ready ─────────────────────────────────────────────────


class IsEnabledTest(SimpleTestCase):
    @override_settings(PGVECTOR_ENABLED=False)
    def test_off(self):
        self.assertFalse(pgvector.is_enabled())

    @override_settings(PGVECTOR_ENABLED=True)
    def test_on(self):
        self.assertTrue(pgvector.is_enabled())

    @override_settings(PGVECTOR_ENABLED=False)
    def test_not_ready_when_off(self):
        connection, cursor = _connection(installed=True)
        self.assertFalse(pgvector.is_ready(connection))
        cursor.execute.assert_not_called()

    @override_settings(PGVECTOR_ENABLED=True)
    def test_ready_needs_extension(self):
        self.assertTrue(pgvector.is_ready(_connection(installed=True)[0]))
        self.assertFalse(pgvector.is_ready(_connection(installed=False)[0]))


# ─── b) ensure_extension ──────────────────────────────────────────────────────


class EnsureExtensionTest(SimpleTestCase):
    @override_settings(PGVECTOR_ENABLED=False)
    def test_off_touches_nothing(self):
        connection, cursor = _connection()
        self.assertFalse(pgvector.ensure_extension(connection))
        cursor.execute.assert_not_called()

    @override_settings(PGVECTOR_ENABLED=True)
    def test_already_installed(self):
        connection, cursor = _connection(installed=True)
        self.assertTrue(pgvector.ensure_extension(connection))
        self.assertFalse(
            any(sql.startswith("CREATE EXTENSION") for sql in _executed(cursor))
        )

    @override_settings(PGVECTOR_ENABLED=True)
    def test_creates_in_public(self):
        connection, cursor = _connection(installed=False)
        self.assertTrue(pgvector.ensure_extension(connection))
        self.assertIn(
            "CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public",
            _executed(cursor),
        )

    @override_settings(PGVECTOR_ENABLED=True)
    def test_permission_denied_is_clear(self):
        connection, _ = _connection(
            installed=False, create_error=Exception("permission denied")
        )
        with self.assertRaises(ImproperlyConfigured) as ctx:
            pgvector.ensure_extension(connection)
        self.assertIn("rds_superuser", str(ctx.exception))


# ─── c) PgvectorOnly ──────────────────────────────────────────────────────────


def _operation():
    return pgvector.PgvectorOnly(
        [
            migrations.CreateModel(
                name="Chunk",
                fields=[
                    ("id", models.BigAutoField(primary_key=True)),
                    ("embedding", pgvector.VectorField(dimensions=3, null=True)),
                ],
            )
        ]
    )


class PgvectorOnlyTest(SimpleTestCase):
    def test_deconstruct_round_trip(self):
        op = _operation()
        name, args, kwargs = op.deconstruct()
        self.assertEqual(name, "PgvectorOnly")
        rebuilt = pgvector.PgvectorOnly(*args, **kwargs)
        self.assertEqual(len(rebuilt.operations), 1)
        self.assertIs(rebuilt.state_operations, rebuilt.database_operations)

    def test_state_always_recorded(self):
        from django.db.migrations.state import ProjectState

        state = ProjectState()
        with override_settings(PGVECTOR_ENABLED=False):
            _operation().state_forwards("testapp", state)
        self.assertIn(("testapp", "chunk"), state.models)

    @override_settings(PGVECTOR_ENABLED=False)
    def test_off_skips_database(self):
        schema_editor = mock.MagicMock()
        with (
            mock.patch.object(
                SeparateDatabaseAndState, "database_forwards"
            ) as forwards,
            mock.patch.object(pgvector, "ensure_extension") as ensure,
        ):
            _operation().database_forwards("testapp", schema_editor, None, None)
        forwards.assert_not_called()
        ensure.assert_not_called()

    @override_settings(PGVECTOR_ENABLED=True)
    def test_on_ensures_extension_then_runs(self):
        schema_editor = mock.MagicMock()
        with (
            mock.patch.object(
                SeparateDatabaseAndState, "database_forwards"
            ) as forwards,
            mock.patch.object(pgvector, "ensure_extension") as ensure,
        ):
            _operation().database_forwards("testapp", schema_editor, "from", "to")
        ensure.assert_called_once_with(schema_editor.connection)
        forwards.assert_called_once()

    @override_settings(PGVECTOR_ENABLED=True)
    def test_backwards_skipped_without_extension(self):
        schema_editor = mock.MagicMock()
        with (
            mock.patch.object(
                SeparateDatabaseAndState, "database_backwards"
            ) as backwards,
            mock.patch.object(pgvector, "extension_installed", return_value=False),
        ):
            _operation().database_backwards("testapp", schema_editor, None, None)
        backwards.assert_not_called()
