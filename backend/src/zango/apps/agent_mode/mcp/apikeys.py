"""API keys for non-human MCP clients (a Slack bot, another agent).

A key is ``zk_`` plus 43 random characters. Only its SHA-256 is stored (the key
is high-entropy, so a plain hash is enough), and the full value is returned once,
when it is created. A key acts as one service user, and what it may see is its
own mode: only apps it created, those plus a chosen list, or everything that
user can open.
"""

from __future__ import annotations

import hashlib
import secrets

from django.utils import timezone


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def looks_like_key(token: str) -> bool:
    from zango.apps.shared.agent_mode.models import McpApiKey

    return token.startswith(McpApiKey.PREFIX)


def create_key(
    *,
    name: str,
    user,
    scopes: list[str],
    app_mode: str,
    app_uuids: list[str],
    expires_at=None,
    created_by_label: str = "",
):
    """Returns ``(McpApiKey, raw_key)``. The raw key cannot be recovered later."""
    from zango.apps.shared.agent_mode.models import McpApiKey

    raw = McpApiKey.PREFIX + secrets.token_urlsafe(32)
    key = McpApiKey.objects.create(
        name=name,
        key_hash=hash_key(raw),
        key_hint=f"{raw[:7]}…{raw[-4:]}",
        user=user,
        scopes=" ".join(scopes),
        app_mode=app_mode,
        app_uuids=[str(u) for u in app_uuids] if app_mode == "selected" else [],
        expires_at=expires_at,
        created_by_label=created_by_label[:255],
    )
    return key, raw


def find_key(raw: str):
    """The live key for this value, or None (unknown, revoked or expired)."""
    from zango.apps.shared.agent_mode.models import McpApiKey

    key = McpApiKey.objects.select_related("user").filter(key_hash=hash_key(raw)).first()
    if key is None or key.is_revoked:
        return None
    if key.expires_at and key.expires_at <= timezone.now():
        return None
    return key


def allowed_apps_for(key) -> list | None:
    """The caller's app allowlist: None means every app the service user can open."""
    if key.app_mode == "all":
        return None
    if key.app_mode == "selected":
        return [str(u) for u in key.app_uuids or []]
    return []  # own: only what this key creates


def touch(key) -> None:
    """Record last use, at most once a minute."""
    now = timezone.now()
    if key.last_used_at and (now - key.last_used_at).total_seconds() < 60:
        return
    type(key).objects.filter(pk=key.pk).update(last_used_at=now)
