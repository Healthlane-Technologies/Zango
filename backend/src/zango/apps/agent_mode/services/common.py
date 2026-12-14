"""Small pieces every Agent Mode service shares."""

from __future__ import annotations

from contextlib import contextmanager


def in_tenant(tenant):
    """Re-enter the tenant schema.

    `on_commit` callbacks run *after* the view returns, by which point
    `set_app_schema_path`'s `schema_context` has already restored `public`.
    Touching a TENANT_APPS table there fails with UndefinedTable — the row is
    committed, the task is queued, and only the callback blows up, so it
    surfaces as a 500 on an operation that actually succeeded.
    """
    from django_tenants.utils import schema_context

    return schema_context(tenant.schema_name)


@contextmanager
def in_app(tenant):
    """Bind ``tenant``'s schema for the block and restore the previous one after.

    The REST views bind through ``set_app_schema_path``; callers outside a
    view (the MCP tools) use this instead.
    """
    from django.db import connection

    previous = getattr(connection, "tenant", None)
    connection.set_tenant(tenant)
    try:
        yield tenant
    finally:
        if previous is not None:
            connection.set_tenant(previous)
        else:
            connection.set_schema_to_public()


def user_label_of(user) -> str:
    """How a person is recorded on Agent Mode rows (created_by, approved_by…)."""
    return (getattr(user, "email", "") or str(user or ""))[:255]


def queue_name() -> str | None:
    from django.conf import settings as dj

    return getattr(dj, "AGENT_MODE_QUEUE", "") or None
