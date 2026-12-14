"""Settings and URLs the MCP and OAuth pieces share."""

from __future__ import annotations

import functools

from django.conf import settings
from django.http import Http404


SCOPE_READ = "apps:read"
SCOPE_CREATE = "apps:create"
SCOPE_WRITE = "requirements:write"
SCOPE_APPROVE = "builds:approve"
SCOPE_CREDENTIALS = "credentials:read"

ALL_SCOPES = [SCOPE_READ, SCOPE_CREATE, SCOPE_WRITE, SCOPE_APPROVE, SCOPE_CREDENTIALS]
# What a client gets when it asks for nothing in particular (Claude asks for
# nothing): everything, test-user passwords included, so a finished app can be
# opened straight away. The person can still untick any of it on the consent page.
DEFAULT_SCOPES = list(ALL_SCOPES)

MCP_PATH = "/mcp"
SERVER_NAME = "zango-agent-mode"


def enabled() -> bool:
    return bool(getattr(settings, "AGENT_MODE_MCP_ENABLED", False))


def base_url(request) -> str:
    """The public origin clients reach, e.g. ``https://studio.example.com``."""
    configured = (getattr(settings, "AGENT_MODE_MCP_BASE_URL", "") or "").rstrip("/")
    if configured:
        return configured
    return f"{request.scheme}://{request.get_host()}"


def resource_url(request) -> str:
    return base_url(request) + MCP_PATH


def preview_seconds() -> int:
    return int(getattr(settings, "AGENT_MODE_MCP_PREVIEW_SECONDS", 1800) or 1800)


def redirect_hosts() -> list[str]:
    return [
        h.strip().lower()
        for h in getattr(settings, "AGENT_MODE_MCP_REDIRECT_HOSTS", []) or []
        if h.strip()
    ]


def mcp_route(view):
    """Gate a view behind the MCP switch and the platform's IP rules.

    Off: 404, as if the routes were not there. On staging/prod the platform
    is internal-IP only; ``AGENT_MODE_MCP_PUBLIC`` opens these routes (only
    these) so Claude's connectors can reach them from the internet.
    """
    from zango.core.decorators import internal_access_only

    gated = internal_access_only(view)

    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if not enabled():
            raise Http404()
        if getattr(settings, "AGENT_MODE_MCP_PUBLIC", False):
            return view(request, *args, **kwargs)
        return gated(request, *args, **kwargs)

    for attr in ("csrf_exempt",):
        if getattr(view, attr, False):
            setattr(wrapper, attr, True)
    return wrapper
