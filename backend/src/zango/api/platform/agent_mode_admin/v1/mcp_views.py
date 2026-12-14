"""Console APIs for Agent Mode over MCP: connected clients and their activity.

GET    mcp/status/                     is MCP on, and where clients connect
GET    mcp/connections/                clients acting for me (any platform user)
DELETE mcp/connections/<client_id>/    disconnect one: revoke my tokens for it
GET    mcp/clients/                    every registered client (super admins)
DELETE mcp/clients/<client_id>/        remove a client and all its tokens (super admins)
GET    mcp/api-keys/                   API keys + form options (super admins)
POST   mcp/api-keys/                   create one; the full key is returned once
DELETE mcp/api-keys/<id>/              revoke
POST   mcp/api-keys/<id>/rotate/       new key, same settings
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
            from zango.apps.shared.agent_mode.models import McpApiKey

            for k in McpApiKey.objects.only("object_uuid", "name"):
                clients.setdefault(k.client_id, f"{k.name} (API key)")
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


# ---------------------------------------------------------------------------
# API keys: static keys for non-human clients (a Slack bot, another agent)
# ---------------------------------------------------------------------------


def _key_row(key, names: dict) -> dict:
    now = timezone.now()
    if key.is_revoked:
        state = "revoked"
    elif key.expires_at and key.expires_at <= now:
        state = "expired"
    else:
        state = "active"
    return {
        "id": str(key.object_uuid),
        "name": key.name,
        "key_hint": key.key_hint,
        "state": state,
        "service_user": getattr(
            getattr(key.user, "platform_user", None), "email", ""
        ) or key.user.email,
        "scopes": key.scopes.split(),
        "app_mode": key.app_mode,
        "apps": [
            {"uuid": str(u), "name": names.get(str(u), str(u))}
            for u in key.app_uuids or []
        ],
        "expires_at": _iso(key.expires_at),
        "created_at": _iso(key.created_at),
        "created_by": key.created_by_label,
        "last_used_at": _iso(key.last_used_at),
    }


def _superadmin_only(request):
    if _is_superadmin(request):
        return None
    return get_api_response(
        False, {"message": "Only super admins can manage API keys."}, 403
    )


class McpApiKeysView(ZangoGenericPlatformAPIView):
    """GET: every key (masked) with what the form needs. POST: create one."""

    def get(self, request, *args, **kwargs):
        from zango.apps.shared.agent_mode.models import McpApiKey
        from zango.apps.shared.platformauth.models import PlatformUserModel
        from zango.apps.shared.tenancy.models import TenantModel

        denied = _superadmin_only(request)
        if denied:
            return denied
        try:
            keys = list(McpApiKey.objects.select_related("user"))
            names = _app_names([u for k in keys for u in (k.app_uuids or [])])
            users = [
                {"email": u.email, "name": u.name, "is_superadmin": u.is_superadmin}
                for u in PlatformUserModel.objects.filter(is_active=True).order_by(
                    "email"
                )
            ]
            apps = [
                {"uuid": str(t.uuid), "name": t.name}
                for t in TenantModel.objects.exclude(schema_name="public").order_by(
                    "name"
                )
            ]
            return get_api_response(
                True,
                {
                    "keys": [_key_row(k, names) for k in keys],
                    "service_users": users,
                    "apps": apps,
                },
                200,
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode mcp: api keys list failed")
            return get_api_response(False, {"message": str(exc)}, 500)

    def post(self, request, *args, **kwargs):
        import datetime

        from zango.apps.agent_mode.mcp import apikeys, config
        from zango.apps.shared.agent_mode.models import McpApiKeyAppMode
        from zango.apps.shared.platformauth.models import PlatformUserModel

        denied = _superadmin_only(request)
        if denied:
            return denied
        data = request.data
        name = (data.get("name") or "").strip()
        if not name:
            return get_api_response(False, {"message": "Give the key a name."}, 400)
        email = (data.get("service_user") or "").strip()
        service = (
            PlatformUserModel.objects.select_related("user")
            .filter(email__iexact=email, is_active=True)
            .first()
        )
        if service is None:
            return get_api_response(
                False, {"message": "Pick an active platform user for the key."}, 400
            )
        scopes = data.get("scopes") or list(config.DEFAULT_SCOPES)
        bad = [s for s in scopes if s not in config.ALL_SCOPES]
        if bad or not scopes:
            return get_api_response(
                False, {"message": f"Unknown scope(s): {' '.join(bad) or 'none'}."}, 400
            )
        mode = data.get("app_mode") or McpApiKeyAppMode.OWN
        if mode not in McpApiKeyAppMode.values:
            return get_api_response(False, {"message": "Unknown app mode."}, 400)
        app_uuids = data.get("app_uuids") or []
        if mode == McpApiKeyAppMode.SELECTED and not app_uuids:
            return get_api_response(
                False, {"message": "Choose at least one app, or use 'own apps only'."}, 400
            )
        expires_at = None
        days = data.get("expires_in_days")
        if days not in (None, "", 0):
            try:
                expires_at = timezone.now() + datetime.timedelta(days=int(days))
            except (TypeError, ValueError):
                return get_api_response(False, {"message": "Expiry must be a number of days."}, 400)
        try:
            key, raw = apikeys.create_key(
                name=name,
                user=service.user,
                scopes=scopes,
                app_mode=mode,
                app_uuids=app_uuids,
                expires_at=expires_at,
                created_by_label=getattr(request.user, "email", "") or str(request.user),
            )
            row = _key_row(key, _app_names(key.app_uuids))
            # The only time the full key is ever returned.
            return get_api_response(True, {"key": row, "secret": raw}, 201)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode mcp: api key create failed")
            return get_api_response(False, {"message": str(exc)}, 500)


class McpApiKeyDetailView(ZangoGenericPlatformAPIView):
    def delete(self, request, key_id, *args, **kwargs):
        """Revoke: the key stops working at once; its row stays for the record."""
        from zango.apps.shared.agent_mode.models import McpApiKey

        denied = _superadmin_only(request)
        if denied:
            return denied
        key = McpApiKey.objects.filter(object_uuid=key_id).first()
        if key is None:
            return get_api_response(False, {"message": "not found"}, 404)
        if not key.is_revoked:
            key.revoked_at = timezone.now()
            key.save(update_fields=["revoked_at"])
        return get_api_response(True, {"revoked": str(key.object_uuid)}, 200)


class McpApiKeyRotateView(ZangoGenericPlatformAPIView):
    def post(self, request, key_id, *args, **kwargs):
        """New key with the same settings; the old one keeps working until revoked."""
        from zango.apps.agent_mode.mcp import apikeys
        from zango.apps.shared.agent_mode.models import McpApiKey

        denied = _superadmin_only(request)
        if denied:
            return denied
        old = McpApiKey.objects.select_related("user").filter(object_uuid=key_id).first()
        if old is None or old.is_revoked:
            return get_api_response(False, {"message": "not found"}, 404)
        key, raw = apikeys.create_key(
            name=f"{old.name} (rotated)"[:120],
            user=old.user,
            scopes=old.scopes.split(),
            app_mode=old.app_mode,
            app_uuids=old.app_uuids,
            expires_at=old.expires_at,
            created_by_label=getattr(request.user, "email", "") or str(request.user),
        )
        return get_api_response(
            True, {"key": _key_row(key, _app_names(key.app_uuids)), "secret": raw}, 201
        )
