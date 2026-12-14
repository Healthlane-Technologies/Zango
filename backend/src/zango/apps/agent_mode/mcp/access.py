"""Which apps an MCP caller may see and change.

The same rule as the console's app list: a superadmin sees every app, anyone
else the apps on their platform user. On top of that, a client the person
limited to some apps sees only those, plus any app it created itself.
Outside that set an app does not exist, as far as the caller can tell.
"""

from __future__ import annotations

from .errors import ToolError


def _created_apps(caller, *, this_client: bool = False) -> list:
    """Apps this person created through MCP (optionally: through this client)."""
    from zango.apps.shared.agent_mode.models import McpBuildSession, McpSessionKind

    qs = McpBuildSession.objects.filter(
        user=caller.user, kind=McpSessionKind.NEW_APP, app_uuid__isnull=False
    )
    if this_client:
        qs = qs.filter(client_id=caller.client_id)
    return list(qs.values_list("app_uuid", flat=True))


def visible_apps(caller):
    """Queryset of the tenants this caller can reach."""
    from django.db.models import Q

    from zango.apps.shared.tenancy.models import TenantModel

    platform_user = caller.platform_user
    qs = TenantModel.objects.exclude(schema_name="public")
    if not platform_user.is_superadmin:
        qs = qs.filter(
            Q(pk__in=platform_user.apps.values("pk"))
            | Q(uuid__in=_created_apps(caller))
        )
    if caller.allowed_apps is not None:
        qs = qs.filter(
            Q(uuid__in=caller.allowed_apps)
            | Q(uuid__in=_created_apps(caller, this_client=True))
        )
    return qs


def tenant_for(caller, app_id):
    """The app's tenant, or ToolError as if it did not exist."""
    import uuid

    try:
        app_uuid = uuid.UUID(str(app_id))
    except (TypeError, ValueError):
        raise ToolError(f"No app with id {app_id}.")
    tenant = visible_apps(caller).filter(uuid=app_uuid).first()
    if tenant is None:
        raise ToolError(f"No app with id {app_id}.")
    return tenant
