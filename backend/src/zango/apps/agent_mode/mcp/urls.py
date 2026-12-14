"""Routes for Agent Mode over MCP, mounted at the platform root (public schema).

All of them answer 404 unless AGENT_MODE_MCP_ENABLED is on, and follow the
platform's internal-IP rule unless AGENT_MODE_MCP_PUBLIC opens them.
"""

from oauth2_provider.views import RevokeTokenView, TokenView

from django.urls import path, re_path

from .config import mcp_route
from .oauth import (
    ConsentView,
    RegisterClientView,
    authorization_server_metadata,
    protected_resource_metadata,
)
from .preview_links import preview_view
from .server import mcp_endpoint


_as_metadata = mcp_route(authorization_server_metadata)
_pr_metadata = mcp_route(protected_resource_metadata)
_mcp = mcp_route(mcp_endpoint)

urlpatterns = [
    # Discovery. Clients may append the resource path (RFC 9728 §3.1, RFC 8414 §3).
    path(".well-known/oauth-authorization-server", _as_metadata),
    re_path(r"^\.well-known/oauth-authorization-server/.+$", _as_metadata),
    path(".well-known/oauth-protected-resource", _pr_metadata),
    re_path(r"^\.well-known/oauth-protected-resource/.+$", _pr_metadata),
    # OAuth 2.1 authorization server.
    path(
        "oauth/authorize/",
        mcp_route(ConsentView.as_view()),
        name="agent-mode-mcp-authorize",
    ),
    path("oauth/token/", mcp_route(TokenView.as_view()), name="agent-mode-mcp-token"),
    path(
        "oauth/revoke_token/",
        mcp_route(RevokeTokenView.as_view()),
        name="agent-mode-mcp-revoke",
    ),
    path(
        "oauth/register/",
        mcp_route(RegisterClientView.as_view()),
        name="agent-mode-mcp-register",
    ),
    # The MCP endpoint (with and without the slash: a POST cannot be redirected).
    path("mcp", _mcp, name="agent-mode-mcp"),
    path("mcp/", _mcp),
    path(
        "mcp/preview/<str:token>/",
        mcp_route(preview_view),
        name="agent-mode-mcp-preview",
    ),
]
