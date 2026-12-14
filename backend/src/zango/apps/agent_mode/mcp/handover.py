"""Handing over a built app: where to open it, its roles, and (behind a scope) test passwords."""

from __future__ import annotations

import logging


log = logging.getLogger(__name__)


def latest_finished_run(requirement_qs=None):
    """The app's newest run that produced a usable app (schema already bound)."""
    from zango.apps.agent_mode.models import AgentRun, RunStatus

    return (
        AgentRun.objects.filter(status__in=[RunStatus.SUCCESS, RunStatus.PARTIAL])
        .order_by("-ended_at", "-queued_at")
        .first()
    )


def public_domain(tenant) -> str:
    """The app's domain that is reachable from outside, if it has one.

    An app's own domain may only resolve on the machine running Zango (local
    development); a tunnel adds a second, public one (``dev_tunnels``). The
    calling agent is somewhere else, so it gets that one.
    """
    from django.conf import settings

    suffixes = [
        s.strip().lower().lstrip(".")
        for s in getattr(settings, "AGENT_MODE_MCP_APP_DOMAIN_SUFFIXES", []) or []
        if s.strip()
    ]
    if not suffixes:
        return ""
    for domain in tenant.domains.order_by("-id").values_list("domain", flat=True):
        name = (domain or "").lower()
        if any(name == s or name.endswith("." + s) for s in suffixes):
            return name
    return ""


def app_url(tenant, request) -> str:
    try:
        from zango.apps.agent_mode.context import app_access

        access = app_access(tenant, request=request)
        public = public_domain(tenant)
        if public:
            return f"https://{public}{access.get('path') or '/'}"
        return access.get("url") or ""
    except Exception:  # noqa: BLE001 - never fail a status call over the URL
        log.exception("agent_mode mcp: could not resolve the app URL")
        return ""


def _users(run) -> list:
    return [u for u in (run.test_users or []) if isinstance(u, dict)] if run else []


def access_payload(tenant, run, request) -> dict:
    """URL, roles and test-user names. Never passwords."""
    users = _users(run)
    return {
        "url": app_url(tenant, request),
        "roles": sorted({u.get("role") for u in users if u.get("role")}),
        "test_users": [
            {"email": u.get("email"), "role": u.get("role")}
            for u in users
            if u.get("status") in ("created", "exists")
        ],
    }


def credentials_payload(tenant, run, request) -> dict:
    """URL and test users with the one-time passwords this run set."""
    users = _users(run)
    return {
        "url": app_url(tenant, request),
        "test_users": [
            {
                "email": u.get("email"),
                "role": u.get("role"),
                "password": u.get("password") or None,
                "note": None
                if u.get("password")
                else "This user existed before the build; its password was not changed.",
            }
            for u in users
            if u.get("status") in ("created", "exists")
        ],
    }
