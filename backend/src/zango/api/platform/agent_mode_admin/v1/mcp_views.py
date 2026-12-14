"""Console APIs for Agent Mode over MCP: connected clients and their activity.

GET    mcp/status/                     is MCP on, and where clients connect
GET    mcp/connections/                clients acting for me (any platform user)
DELETE mcp/connections/<client_id>/    disconnect one: revoke my tokens for it
GET    mcp/clients/                    every registered client (super admins)
DELETE mcp/clients/<client_id>/        remove a client and all its tokens (super admins)
GET    mcp/activity/?app_uuid=&limit=  tool calls: mine, or everyone's for super admins
"""

from __future__ import annotations

import logging

from django.utils import timezone

from zango.core.api import ZangoGenericPlatformAPIView, get_api_response


log = logging.getLogger(__name__)


def _iso(value):
    return value.isoformat() if value else None


def _is_superadmin(request) -> bool:
    platform_user = getattr(request.user, "platform_user", None)
    return bool(platform_user and platform_user.is_superadmin)


def _app_names(uuids) -> dict:
    from zango.apps.shared.tenancy.models import TenantModel

    uuids = [u for u in uuids if u]
    return {
        str(t.uuid): t.name
        for t in TenantModel.objects.filter(uuid__in=uuids).only("uuid", "name")
    }


class McpStatusView(ZangoGenericPlatformAPIView):
    def get(self, request, *args, **kwargs):
        from django.conf import settings

        from zango.apps.agent_mode.mcp import config

        try:
            from oauth2_provider.scopes import get_scopes_backend

            scopes = get_scopes_backend().get_all_scopes()
            return get_api_response(
                True,
                {
                    "enabled": config.enabled(),
                    "public": bool(getattr(settings, "AGENT_MODE_MCP_PUBLIC", False)),
                    "endpoint_url": config.resource_url(request),
                    "scopes": [
                        {"value": s, "label": scopes.get(s, s)}
                        for s in config.ALL_SCOPES
                    ],
                    "is_superadmin": _is_superadmin(request),
                },
                200,
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode mcp: status failed")
            return get_api_response(False, {"message": str(exc)}, 500)


def _revoke_for(user, client_id) -> int:
    """Delete one person's grants and tokens for one client; returns tokens removed."""
    from oauth2_provider.models import (
        get_access_token_model,
        get_grant_model,
        get_refresh_token_model,
    )

    AccessToken = get_access_token_model()
    removed = AccessToken.objects.filter(
        user=user, application__client_id=client_id
    ).count()
    get_refresh_token_model().objects.filter(
        user=user, application__client_id=client_id
    ).delete()
    AccessToken.objects.filter(user=user, application__client_id=client_id).delete()
    get_grant_model().objects.filter(
        user=user, application__client_id=client_id
    ).delete()
    return removed


class McpConnectionsView(ZangoGenericPlatformAPIView):
    def get(self, request, *args, **kwargs):
        from oauth2_provider.models import get_access_token_model, get_application_model

        from zango.apps.shared.agent_mode.models import (
            McpBuildSession,
            McpClientConsent,
        )

        try:
            consents = list(McpClientConsent.objects.filter(user=request.user))
            apps = {
                a.client_id: a
                for a in get_application_model().objects.filter(
                    client_id__in=[c.client_id for c in consents]
                )
            }
            live = get_access_token_model().objects.filter(
                user=request.user, expires__gt=timezone.now()
            )
            names = _app_names([u for c in consents for u in (c.app_uuids or [])])
            rows = []
            for c in consents:
                app = apps.get(c.client_id)
                if app is None:
                    continue
                rows.append(
                    {
                        "client_id": c.client_id,
                        "name": app.name,
                        "scopes": c.scopes.split(),
                        "apps": [
                            {"uuid": str(u), "name": names.get(str(u), str(u))}
                            for u in c.app_uuids or []
                        ],
                        "connected_at": _iso(c.created_at),
                        "last_used_at": _iso(c.last_used_at),
                        "active": live.filter(application=app).exists(),
                        "sessions": McpBuildSession.objects.filter(
                            user=request.user, client_id=c.client_id
                        ).count(),
                    }
                )
            rows.sort(
                key=lambda r: r["last_used_at"] or r["connected_at"] or "", reverse=True
            )
            return get_api_response(True, {"connections": rows}, 200)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode mcp: connections failed")
            return get_api_response(False, {"message": str(exc)}, 500)


class McpConnectionDetailView(ZangoGenericPlatformAPIView):
    def delete(self, request, client_id, *args, **kwargs):
        from zango.apps.shared.agent_mode.models import McpClientConsent

        try:
            removed = _revoke_for(request.user, client_id)
            McpClientConsent.objects.filter(
                user=request.user, client_id=client_id
            ).delete()
            return get_api_response(True, {"revoked_tokens": removed}, 200)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode mcp: disconnect failed")
            return get_api_response(False, {"message": str(exc)}, 500)


class McpClientsView(ZangoGenericPlatformAPIView):
    def get(self, request, *args, **kwargs):
        from oauth2_provider.models import get_access_token_model, get_application_model

        from zango.apps.shared.agent_mode.models import (
            McpClientConsent,
            McpRegisteredClient,
        )

        if not _is_superadmin(request):
            return get_api_response(
                False, {"message": "Only super admins can see every client."}, 403
            )
        try:
            meta = {c.client_id: c for c in McpRegisteredClient.objects.all()}
            live = get_access_token_model().objects.filter(expires__gt=timezone.now())
            rows = []
            for app in get_application_model().objects.order_by("-created"):
                info = meta.get(app.client_id)
                rows.append(
                    {
                        "client_id": app.client_id,
                        "name": app.name,
                        "client_type": app.client_type,
                        "grant_type": app.authorization_grant_type,
                        "origin": "self-registered"
                        if info and info.dynamic
                        else "added by an admin",
                        "redirect_hosts": sorted(
                            {
                                u.split("/")[2]
                                for u in app.redirect_uris.split()
                                if "://" in u
                            }
                        ),
                        "created_at": _iso(app.created),
                        "people": McpClientConsent.objects.filter(
                            client_id=app.client_id
                        ).count(),
                        "live_tokens": live.filter(application=app).count(),
                    }
                )
            return get_api_response(True, {"clients": rows}, 200)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode mcp: clients failed")
            return get_api_response(False, {"message": str(exc)}, 500)


class McpClientDetailView(ZangoGenericPlatformAPIView):
    def delete(self, request, client_id, *args, **kwargs):
        from oauth2_provider.models import get_application_model

        from zango.apps.shared.agent_mode.models import (
            McpClientConsent,
            McpRegisteredClient,
        )

        if not _is_superadmin(request):
            return get_api_response(
                False, {"message": "Only super admins can remove clients."}, 403
            )
        try:
            app = get_application_model().objects.filter(client_id=client_id).first()
            if app is None:
                return get_api_response(False, {"message": "not found"}, 404)
            app.delete()  # its grants and tokens go with it
            McpClientConsent.objects.filter(client_id=client_id).delete()
            McpRegisteredClient.objects.filter(client_id=client_id).delete()
            return get_api_response(True, {"removed": client_id}, 200)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode mcp: client remove failed")
            return get_api_response(False, {"message": str(exc)}, 500)


class McpActivityView(ZangoGenericPlatformAPIView):
    def get(self, request, *args, **kwargs):
        from oauth2_provider.models import get_application_model

        from zango.apps.shared.agent_mode.models import McpAuditEntry

        try:
            qs = McpAuditEntry.objects.select_related("user")
            if not _is_superadmin(request):
                qs = qs.filter(user=request.user)
            if request.GET.get("app_uuid"):
                qs = qs.filter(app_uuid=request.GET["app_uuid"])
            if not request.GET.get("all"):
                # Polling (get_session every few seconds) would bury the steps people care
                # about: show actions, refusals and password reads. ?all=1 shows everything.
                from django.db.models import Q

                from zango.apps.agent_mode.mcp.tools import REGISTRY

                reads = [
                    t.name
                    for t in REGISTRY.values()
                    if t.read_only and t.rate != "credentials"
                ]
                qs = qs.exclude(Q(tool__in=reads) & Q(ok=True))
            try:
                limit = max(1, min(200, int(request.GET.get("limit", 50))))
            except ValueError:
                limit = 50
            rows = list(qs[:limit])
            names = _app_names([str(r.app_uuid) for r in rows if r.app_uuid])
            clients = {
                a.client_id: a.name
                for a in get_application_model()
                .objects.filter(client_id__in={r.client_id for r in rows})
                .only("client_id", "name")
            }
            return get_api_response(
                True,
                {
                    "activity": [
                        {
                            "id": r.pk,
                            "at": _iso(r.created_at),
                            "tool": r.tool,
                            "ok": r.ok,
                            "status": r.status,
                            "message": r.message,
                            "user": getattr(r.user, "email", "") if r.user else "",
                            "client": clients.get(r.client_id, r.client_id),
                            "app": {
                                "uuid": str(r.app_uuid),
                                "name": names.get(str(r.app_uuid), ""),
                            }
                            if r.app_uuid
                            else None,
                            "session_id": str(r.session_uuid)
                            if r.session_uuid
                            else None,
                        }
                        for r in rows
                    ]
                },
                200,
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode mcp: activity failed")
            return get_api_response(False, {"message": str(exc)}, 500)
