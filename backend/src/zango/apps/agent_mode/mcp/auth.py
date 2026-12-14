"""Who is calling the MCP endpoint: an OAuth access token resolved to a platform user.

Only tokens issued by Zango's own authorization server are accepted here, and
those tokens are accepted nowhere else (the other platform APIs use session and
Knox auth), so an MCP token cannot be replayed against the rest of the platform.
"""

from __future__ import annotations

import logging

from dataclasses import dataclass, field

from django.http import JsonResponse
from django.utils import timezone

from . import apikeys, config


log = logging.getLogger(__name__)


@dataclass
class McpCaller:
    user: object
    client_id: str
    client_name: str
    scopes: set = field(default_factory=set)
    # None: every app the person can open. A list: only these (plus apps this
    # client created through MCP).
    allowed_apps: list | None = None

    @property
    def is_api_key(self) -> bool:
        return self.client_id.startswith("apikey_")

    @property
    def platform_user(self):
        return getattr(self.user, "platform_user", None)

    @property
    def label(self) -> str:
        email = (
            getattr(self.platform_user, "email", "")
            or getattr(self.user, "email", "")
            or str(self.user)
        )
        return f"{email} via {self.client_name or 'MCP'}"[:255]

    def has(self, scope: str) -> bool:
        return scope in self.scopes


def authenticate(request) -> McpCaller | None:
    """The caller behind ``Authorization: Bearer …``, or None if there is no valid one."""
    header = request.headers.get("Authorization") or ""
    if not header.lower().startswith("bearer "):
        return None
    bearer = header[7:].strip()
    if apikeys.looks_like_key(bearer):
        return _authenticate_key(bearer)
    from oauth2_provider.oauth2_backends import get_oauthlib_core

    try:
        valid, oauth_request = get_oauthlib_core().verify_request(request, scopes=[])
    except Exception:  # noqa: BLE001 - a malformed token is just not a caller
        log.exception("agent_mode mcp: token check failed")
        return None
    if not valid:
        return None

    token = oauth_request.access_token
    application = token.application
    # Client credentials: no person signed in, the client acts as its service user.
    user = token.user or getattr(application, "user", None)
    if user is None or not user.is_active:
        return None
    platform_user = getattr(user, "platform_user", None)
    if platform_user is None or not platform_user.is_active:
        return None

    from zango.apps.shared.agent_mode.models import McpClientConsent

    consent = McpClientConsent.objects.filter(
        user=user, client_id=application.client_id
    ).first()
    if consent is not None:
        _touch(consent)

    return McpCaller(
        user=user,
        client_id=application.client_id,
        client_name=application.name or "",
        scopes=set((token.scope or "").split()),
        allowed_apps=[str(a) for a in consent.app_uuids]
        if consent is not None and consent.app_uuids
        else None,
    )


def _authenticate_key(raw: str) -> McpCaller | None:
    """An API key: acts as its service user, limited to its scopes and app mode."""
    key = apikeys.find_key(raw)
    if key is None or not key.user.is_active:
        return None
    platform_user = getattr(key.user, "platform_user", None)
    if platform_user is None or not platform_user.is_active:
        return None
    apikeys.touch(key)
    return McpCaller(
        user=key.user,
        client_id=key.client_id,
        client_name=key.name,
        scopes=set(key.scopes.split()),
        allowed_apps=apikeys.allowed_apps_for(key),
    )


def _touch(consent) -> None:
    """Record last use, at most once a minute (it shows in the console)."""
    now = timezone.now()
    if consent.last_used_at and (now - consent.last_used_at).total_seconds() < 60:
        return
    type(consent).objects.filter(pk=consent.pk).update(last_used_at=now)


def unauthorized(request, *, error: str = "") -> JsonResponse:
    """401 that tells an MCP client where to go to get a token (RFC 9728)."""
    metadata = config.base_url(request) + "/.well-known/oauth-protected-resource"
    challenge = f'Bearer resource_metadata="{metadata}"'
    if error:
        challenge += f', error="{error}"'
    response = JsonResponse(
        {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32001, "message": "Sign in to Zango to use Agent Mode."},
        },
        status=401,
    )
    response["WWW-Authenticate"] = challenge
    response["Access-Control-Expose-Headers"] = "WWW-Authenticate"
    return response
