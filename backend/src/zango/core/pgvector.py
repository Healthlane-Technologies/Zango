"""Optional pgvector support, switched by the PGVECTOR_ENABLED env setting.

pgvector lets Postgres store embeddings (``vector`` columns) and find the
nearest ones with an index. The extension lives once per database in the
``public`` schema; each app keeps its own vector tables in its tenant schema.

PGVECTOR_ENABLED=false (default): nothing is created, and app migrations
wrapped in ``PgvectorOnly`` record their models without touching the
database. Apps should check ``is_enabled()`` before querying those tables.

PGVECTOR_ENABLED=true: migrations create the extension automatically
(``CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public``) and then run
the wrapped operations. The database user needs the right to create the
extension (superuser, or ``rds_superuser`` on Amazon RDS); otherwise the
migration stops with a message saying so.

Usage in an app::

    from zango.core.pgvector import CosineDistance, HnswIndex, VectorField

    # migration
    from zango.core.pgvector import PgvectorOnly
    operations = [PgvectorOnly([migrations.CreateModel(...)])]

Turning it on later in an environment whose app migration already ran with
it off: set PGVECTOR_ENABLED=true, migrate the app back to the migration
before its ``PgvectorOnly`` one, then forward again.
"""

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import connection as default_connection
from django.db.migrations.operations import SeparateDatabaseAndState
from pgvector.django import (  # noqa: F401  (re-exported for apps)
    CosineDistance,
    HnswIndex,
    IvfflatIndex,
    L2Distance,
    MaxInnerProduct,
    VectorExtension,
    VectorField,
)

EXTENSION = "vector"
EXTENSION_SCHEMA = "public"


def is_enabled() -> bool:
    """True when this environment has PGVECTOR_ENABLED=true."""
    return bool(getattr(settings, "PGVECTOR_ENABLED", False))


def extension_installed(connection=None) -> bool:
    """True when the vector extension exists in this database."""
    connection = connection or default_connection
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_extension WHERE extname = %s", [EXTENSION])
        return cursor.fetchone() is not None


def is_ready(connection=None) -> bool:
    """Enabled by setting and the extension exists: safe to query vector tables."""
    if not is_enabled():
        return False
    try:
        return extension_installed(connection)
    except Exception:
        return False


def ensure_extension(connection=None) -> bool:
    """Create the extension in ``public`` when enabled. Returns True if present.

    Does nothing (returns False) when PGVECTOR_ENABLED is off.
    """
    if not is_enabled():
        return False
    connection = connection or default_connection
    if extension_installed(connection):
        return True
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                f"CREATE EXTENSION IF NOT EXISTS {EXTENSION} "
                f"WITH SCHEMA {EXTENSION_SCHEMA}"
            )
    except Exception as exc:
        raise ImproperlyConfigured(
            "PGVECTOR_ENABLED is true but the database user could not create "
            "the 'vector' extension. Give this user the right to create it "
            "(superuser, or rds_superuser on Amazon RDS), or have an admin run "
            "'CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;' once "
            f"on this database. Original error: {exc}"
        ) from exc
    return True


class PgvectorOnly(SeparateDatabaseAndState):
    """Migration operations that touch the database only when pgvector is on.

    The model state is always recorded, so migration history stays the same
    in every environment. When PGVECTOR_ENABLED is true, the extension is
    created first if missing, then the operations run.
    """

    def __init__(self, operations):
        self.operations = list(operations)
        super().__init__(
            database_operations=self.operations, state_operations=self.operations
        )

    def deconstruct(self):
        return (self.__class__.__qualname__, [self.operations], {})

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if not is_enabled():
            return
        ensure_extension(schema_editor.connection)
        super().database_forwards(app_label, schema_editor, from_state, to_state)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        if not is_enabled() or not extension_installed(schema_editor.connection):
            return
        super().database_backwards(app_label, schema_editor, from_state, to_state)

    def describe(self):
        return "Operations run only when PGVECTOR_ENABLED is true"
