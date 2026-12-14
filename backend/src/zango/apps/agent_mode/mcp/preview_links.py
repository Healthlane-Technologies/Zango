"""Signed, short-lived links to a requirement's prototype preview.

The console shows the prototype behind a login. A calling agent's human has no
console session, so MCP hands out a link that works without one: read-only,
locked down like the console frame, never indexed, and pinned to the prototype
that was current when the link was made (a link shared for review keeps showing
what was reviewed).
"""

from __future__ import annotations

import logging

from django.core import signing
from django.http import HttpResponse

from . import config


log = logging.getLogger(__name__)

SALT = "zango.agent_mode.mcp.preview"


def make_link(request, *, app_uuid, requirement, baseline: bool = False) -> dict | None:
    """``{url, expires_in_seconds, revision}`` for the current prototype, or None if there is none."""
    if baseline:
        from zango.apps.agent_mode.prototype_changes import current_app_requirement

        if current_app_requirement(requirement) is None:
            return None
    elif not requirement.prototype_parts:
        return None
    token = signing.dumps(
        {
            "a": str(app_uuid),
            "r": str(requirement.object_uuid),
            "h": "" if baseline else requirement.prototype_hash,
            "b": 1 if baseline else 0,
        },
        salt=SALT,
        compress=True,
    )
    return {
        "url": f"{config.base_url(request)}/mcp/preview/{token}/",
        "expires_in_seconds": config.preview_seconds(),
        "revision": None if baseline else requirement.prototype_revision,
    }


def _page(status: int, title: str, body: str) -> HttpResponse:
    html = (
        "<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
        f"<title>{title}</title>"
        "<body style='font:16px/1.5 system-ui,sans-serif;max-width:560px;margin:15vh auto;padding:0 16px'>"
        f"<h1 style='font-size:22px'>{title}</h1><p>{body}</p></body>"
    )
    response = HttpResponse(
        html, status=status, content_type="text/html; charset=utf-8"
    )
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Cache-Control"] = "no-store"
    return response


STALE_BANNER = (
    "<div style=\"position:sticky;top:0;z-index:2147483647;background:#fef3c7;"
    "color:#78350f;font:13px/1.4 system-ui,sans-serif;padding:8px 14px;"
    "border-bottom:1px solid #fcd34d\">This preview was updated after the link was made. "
    "You are seeing the latest design.</div>"
)


def _with_banner(html: str) -> str:
    """Put the notice at the top of the page body (or the top of the page)."""
    import re

    match = re.search(r"<body[^>]*>", html, flags=re.IGNORECASE)
    if match is None:
        return STALE_BANNER + html
    return html[: match.end()] + STALE_BANNER + html[match.end() :]


def preview_view(request, token: str, *args, **kwargs):
    """GET /mcp/preview/<token>/ — the prototype, no login needed while the link is valid."""
    from zango.apps.agent_mode.models import AgentRequirement, AgentRequirementVersion
    from zango.apps.agent_mode.services.common import in_app
    from zango.apps.agent_mode.services.prototypes import (
        prototype_headers,
        render_prototype,
    )
    from zango.apps.shared.tenancy.models import TenantModel

    try:
        data = signing.loads(token, salt=SALT, max_age=config.preview_seconds())
    except signing.SignatureExpired:
        return _page(
            410, "This preview link has expired", "Ask the agent for a new link."
        )
    except signing.BadSignature:
        return _page(404, "Preview not found", "This link is not valid.")

    tenant = TenantModel.objects.filter(uuid=data.get("a")).first()
    if tenant is None:
        return _page(404, "Preview not found", "The app no longer exists.")
    try:
        with in_app(tenant):
            req = AgentRequirement.objects.filter(object_uuid=data.get("r")).first()
            if req is None:
                return _page(
                    404, "Preview not found", "The requirement no longer exists."
                )
            version = None
            stale = False
            if not data.get("b") and data.get("h") != req.prototype_hash:
                row = (
                    AgentRequirementVersion.objects.filter(
                        requirement=req, prototype_hash=data.get("h")
                    )
                    .order_by("-version")
                    .first()
                )
                if row is None:
                    # The saved version is gone (the analyst kept revising). Show
                    # the latest, and say so, rather than a dead link.
                    stale = True
                else:
                    version = row.version
            code, page = render_prototype(
                req, version=version, baseline=bool(data.get("b"))
            )
            if code != 200:
                return _page(404, "Preview not available", page.get("message", ""))
            if stale:
                response = HttpResponse(
                    _with_banner(page.html()), content_type="text/html; charset=utf-8"
                )
                prototype_headers(response, page.etag)
                response["Cache-Control"] = "no-store"
                del response["ETag"]  # the banner makes it differ from the plain page
                response["X-Robots-Tag"] = "noindex, nofollow"
                response["Referrer-Policy"] = "no-referrer"
                return response
            if request.headers.get("If-None-Match") == page.etag:
                return HttpResponse(status=304)
            response = HttpResponse(
                page.html(), content_type="text/html; charset=utf-8"
            )
    except Exception:  # noqa: BLE001
        log.exception("agent_mode mcp: preview failed")
        return _page(
            500, "Preview not available", "Something went wrong showing this preview."
        )
    prototype_headers(response, page.etag)
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Referrer-Policy"] = "no-referrer"
    return response
