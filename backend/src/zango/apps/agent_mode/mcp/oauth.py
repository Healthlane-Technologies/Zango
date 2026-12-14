"""Zango as an OAuth 2.1 authorization server for the MCP endpoint.

django-oauth-toolkit does authorize, token, revoke, PKCE, refresh tokens and
client credentials. This module adds what it does not ship and the MCP
authorization spec needs:

- discovery metadata (RFC 8414 authorization server, RFC 9728 protected resource);
- dynamic client registration (RFC 7591), so Claude registers itself from the URL alone;
- a consent page in the platform's look, where a person picks scopes and can
  limit the client to some of their apps;
- PKCE for every public client, and a default scope set when a client asks for none.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import secrets
import time

from urllib.parse import urlparse

from oauth2_provider.oauth2_validators import OAuth2Validator
from oauth2_provider.views import AuthorizationView

from django import forms
from django.http import HttpResponseForbidden, JsonResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from . import config


log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Toolkit hooks (named in settings.OAUTH2_PROVIDER)
# ---------------------------------------------------------------------------


def pkce_required(client_id: str) -> bool:
    """PKCE for public clients (no secret); confidential ones may use it too."""
    from oauth2_provider.models import get_application_model

    app = get_application_model().objects.filter(client_id=client_id).first()
    return app is None or app.client_type == app.CLIENT_PUBLIC


def _service_scopes(client) -> list | None:
    """A client-credentials client may have only the scopes set for it when it was registered."""
    if (
        client is None
        or client.authorization_grant_type != client.GRANT_CLIENT_CREDENTIALS
    ):
        return None
    from zango.apps.shared.agent_mode.models import McpClientConsent

    consent = McpClientConsent.objects.filter(client_id=client.client_id).first()
    return (consent.scopes.split() if consent else []) or []


class McpOAuth2Validator(OAuth2Validator):
    def get_default_scopes(self, client_id, request, *args, **kwargs):
        service = _service_scopes(getattr(request, "client", None))
        return service if service is not None else list(config.DEFAULT_SCOPES)

    def validate_scopes(self, client_id, scopes, client, request, *args, **kwargs):
        service = _service_scopes(client)
        allowed = set(service) if service is not None else set(config.ALL_SCOPES)
        return set(scopes or []).issubset(allowed)


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def _cors(response):
    # Browser-based MCP clients read discovery cross-origin; nothing here is secret.
    response["Access-Control-Allow-Origin"] = "*"
    response["Access-Control-Allow-Headers"] = (
        "Authorization, Content-Type, mcp-protocol-version"
    )
    response["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


def authorization_server_metadata(request, *args, **kwargs):
    """RFC 8414: where to log in, get tokens and register."""
    base = config.base_url(request)
    return _cors(
        JsonResponse(
            {
                "issuer": base,
                "authorization_endpoint": f"{base}/oauth/authorize/",
                "token_endpoint": f"{base}/oauth/token/",
                "registration_endpoint": f"{base}/oauth/register/",
                "revocation_endpoint": f"{base}/oauth/revoke_token/",
                "scopes_supported": config.ALL_SCOPES,
                "response_types_supported": ["code"],
                "grant_types_supported": [
                    "authorization_code",
                    "refresh_token",
                    "client_credentials",
                ],
                "token_endpoint_auth_methods_supported": [
                    "client_secret_basic",
                    "client_secret_post",
                    "none",
                ],
                "code_challenge_methods_supported": ["S256"],
                "service_documentation": f"{base}/mcp",
            }
        )
    )


def protected_resource_metadata(request, *args, **kwargs):
    """RFC 9728: which authorization server guards the MCP endpoint."""
    base = config.base_url(request)
    return _cors(
        JsonResponse(
            {
                "resource": config.resource_url(request),
                "authorization_servers": [base],
                "scopes_supported": config.ALL_SCOPES,
                "bearer_methods_supported": ["header"],
                "resource_name": "Zango Agent Mode",
            }
        )
    )


# ---------------------------------------------------------------------------
# Dynamic client registration (RFC 7591)
# ---------------------------------------------------------------------------

MAX_REDIRECT_URIS = 5
REGISTRATIONS_PER_HOUR = 30


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def redirect_uri_problem(uri: str) -> str | None:
    """Why a self-registered client may not use ``uri``; None when it may.

    https to a host on the allowed list (Claude's), or http(s) to loopback
    for local clients such as Claude Code. Never a fragment.
    """
    try:
        parsed = urlparse(uri)
    except ValueError:
        return "is not a URL"
    host = (parsed.hostname or "").lower()
    if parsed.fragment:
        return "must not have a fragment"
    if parsed.scheme not in ("http", "https") or not host:
        return "must be an http or https URL"
    if _is_loopback(host):
        return None
    if parsed.scheme != "https":
        return "must use https unless it points at this machine"
    allowed = config.redirect_hosts()
    if any(host == h or host.endswith("." + h) for h in allowed):
        return None
    return f"host {host} is not allowed for self-registered clients"


def _client_ip(request) -> str:
    from ipware.ip import get_client_ip

    ip, _ = get_client_ip(request)
    return ip or ""


def _registration_throttled(ip: str) -> bool:
    from django.core.cache import cache

    key = f"agent_mode_mcp:register:{ip}:{int(time.time() // 3600)}"
    try:
        count = cache.get_or_set(key, 0, 3600)
        cache.incr(key)
    except Exception:  # noqa: BLE001 - no cache, no throttle
        return False
    return count >= REGISTRATIONS_PER_HOUR


def _register_error(code: str, description: str, status: int = 400):
    return _cors(
        JsonResponse({"error": code, "error_description": description}, status=status)
    )


@method_decorator(csrf_exempt, name="dispatch")
class RegisterClientView(View):
    """POST /oauth/register/ — a client registers itself and gets a client_id.

    Registering grants nothing on its own: a person still has to log in and
    approve the client on the consent page before it can act.
    """

    def options(self, request, *args, **kwargs):
        return _cors(JsonResponse({}))

    def post(self, request, *args, **kwargs):
        from oauth2_provider.models import get_application_model

        from zango.apps.shared.agent_mode.models import McpRegisteredClient

        ip = _client_ip(request)
        if _registration_throttled(ip):
            return _register_error(
                "invalid_client_metadata", "Too many registrations; try later.", 429
            )
        try:
            meta = json.loads(request.body or b"{}")
        except ValueError:
            return _register_error("invalid_client_metadata", "Body must be JSON.")
        if not isinstance(meta, dict):
            return _register_error("invalid_client_metadata", "Body must be an object.")

        uris = meta.get("redirect_uris") or []
        if not isinstance(uris, list) or not uris or len(uris) > MAX_REDIRECT_URIS:
            return _register_error(
                "invalid_redirect_uri",
                f"Give between 1 and {MAX_REDIRECT_URIS} redirect_uris.",
            )
        for uri in uris:
            problem = redirect_uri_problem(str(uri))
            if problem:
                return _register_error(
                    "invalid_redirect_uri", f"redirect_uri {uri} {problem}."
                )

        grant_types = meta.get("grant_types") or ["authorization_code", "refresh_token"]
        if not set(grant_types) <= {"authorization_code", "refresh_token"}:
            return _register_error(
                "invalid_client_metadata",
                "Self-registered clients may use authorization_code and refresh_token only.",
            )
        response_types = meta.get("response_types") or ["code"]
        if response_types != ["code"]:
            return _register_error(
                "invalid_client_metadata", "Only response_type code is supported."
            )
        auth_method = meta.get("token_endpoint_auth_method") or "client_secret_basic"
        if auth_method not in ("none", "client_secret_basic", "client_secret_post"):
            return _register_error(
                "invalid_client_metadata",
                f"token_endpoint_auth_method {auth_method} is not supported.",
            )

        name = " ".join(str(meta.get("client_name") or "MCP client").split())[:200]
        Application = get_application_model()
        public = auth_method == "none"
        secret = "" if public else secrets.token_urlsafe(48)
        app = Application(
            name=name,
            user=None,
            client_type=Application.CLIENT_PUBLIC
            if public
            else Application.CLIENT_CONFIDENTIAL,
            authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
            redirect_uris=" ".join(str(u) for u in uris),
            skip_authorization=False,
            algorithm="",
        )
        if secret:
            app.client_secret = (
                secret  # hashed on save; the plain value is shown once, here
            )
        app.save()
        McpRegisteredClient.objects.create(
            client_id=app.client_id,
            dynamic=True,
            registered_from=ip[:64],
            software=str(meta.get("software_id") or meta.get("software_version") or "")[
                :255
            ],
        )

        body = {
            "client_id": app.client_id,
            "client_id_issued_at": int(time.time()),
            "client_name": name,
            "redirect_uris": uris,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": auth_method,
            "scope": " ".join(config.DEFAULT_SCOPES),
        }
        if secret:
            body["client_secret"] = secret
            body["client_secret_expires_at"] = 0
        return _cors(JsonResponse(body, status=201))


# ---------------------------------------------------------------------------
# Consent
# ---------------------------------------------------------------------------


def apps_for(user) -> list:
    """(uuid, name) of the apps this platform user can open."""
    from zango.apps.shared.tenancy.models import TenantModel

    platform_user = getattr(user, "platform_user", None)
    if platform_user is None:
        return []
    qs = TenantModel.objects.exclude(schema_name="public")
    if not platform_user.is_superadmin:
        qs = platform_user.apps.all()
    return [(str(t.uuid), t.name) for t in qs.order_by("name")]


# How each permission reads on the consent page: (title, what it lets the agent do).
SCOPE_COPY = {
    config.SCOPE_READ: (
        "See your apps and builds",
        "Your app list, specs, previews and how builds are going.",
    ),
    config.SCOPE_CREATE: (
        "Create new apps",
        "Start new apps from a description or a template.",
    ),
    config.SCOPE_WRITE: (
        "Shape requirements",
        "Answer the analyst's questions, add documents, edit specs and start changes.",
    ),
    config.SCOPE_APPROVE: (
        "Approve and build",
        "Approve a spec and start, continue or stop its build.",
    ),
    config.SCOPE_CREDENTIALS: (
        "See test-user passwords",
        "Sign-in details for the test users of the apps it builds, so it can hand you "
        "a working login. They are kept in the agent's chat history.",
    ),
}


class ConsentForm(forms.Form):
    """The toolkit's AllowForm fields, plus what the person narrows down."""

    allow = forms.BooleanField(required=False)
    redirect_uri = forms.CharField(widget=forms.HiddenInput())
    scope = forms.CharField(widget=forms.HiddenInput())
    nonce = forms.CharField(required=False, widget=forms.HiddenInput())
    client_id = forms.CharField(widget=forms.HiddenInput())
    state = forms.CharField(required=False, widget=forms.HiddenInput())
    response_type = forms.CharField(widget=forms.HiddenInput())
    code_challenge = forms.CharField(required=False, widget=forms.HiddenInput())
    code_challenge_method = forms.CharField(required=False, widget=forms.HiddenInput())
    claims = forms.CharField(required=False, widget=forms.HiddenInput())
    granted = forms.MultipleChoiceField(
        required=False,
        choices=[(s, s) for s in config.ALL_SCOPES],
        widget=forms.CheckboxSelectMultiple,
    )
    limit_apps = forms.BooleanField(required=False)
    apps = forms.MultipleChoiceField(required=False, choices=[])

    def __init__(self, *args, app_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["apps"].choices = list(app_choices)


class ConsentView(AuthorizationView):
    """GET shows who is asking for what; POST grants (or refuses) it."""

    template_name = "agent_mode_mcp/authorize.html"
    form_class = ConsentForm
    login_url = "/auth/login/"

    def dispatch(self, request, *args, **kwargs):
        user = request.user
        if user.is_authenticated:
            platform_user = getattr(user, "platform_user", None)
            if platform_user is None or not platform_user.is_active:
                return HttpResponseForbidden(
                    "Only platform users can connect clients to Agent Mode."
                )
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["app_choices"] = apps_for(self.request.user)
        return kwargs

    def get_initial(self):
        initial = super().get_initial()
        initial["granted"] = (initial.get("scope") or "").split()
        return initial

    def get_context_data(self, **kwargs):
        from oauth2_provider.scopes import get_scopes_backend

        ctx = super().get_context_data(**kwargs)
        all_scopes = get_scopes_backend().get_all_scopes()
        requested = list(ctx.get("scopes") or [])
        ctx["scope_rows"] = [
            {
                "value": s,
                "title": SCOPE_COPY.get(s, (all_scopes.get(s, s), ""))[0],
                "detail": SCOPE_COPY.get(s, ("", all_scopes.get(s, "")))[1],
                "sensitive": s == config.SCOPE_CREDENTIALS,
            }
            for s in requested
        ]
        ctx["app_rows"] = apps_for(self.request.user)
        application = ctx.get("application")
        redirect = ctx.get("redirect_uri") or ""
        ctx["redirect_host"] = urlparse(redirect).hostname or redirect
        ctx["client_name"] = getattr(application, "name", "") or "An MCP client"
        platform_user = getattr(self.request.user, "platform_user", None)
        ctx["user_email"] = getattr(platform_user, "email", "") or getattr(
            self.request.user, "email", ""
        )
        ctx["user_name"] = getattr(platform_user, "name", "") or ""
        ctx["client_initial"] = (ctx["client_name"][:1] or "?").upper()
        return ctx

    def form_valid(self, form):
        from zango.apps.shared.agent_mode.models import McpClientConsent

        requested = (form.cleaned_data.get("scope") or "").split()
        granted = [s for s in form.cleaned_data.get("granted") or [] if s in requested]
        if form.cleaned_data.get("allow"):
            if not granted:
                form.cleaned_data["allow"] = False
            else:
                form.cleaned_data["scope"] = " ".join(granted)
                apps = (
                    [str(a) for a in form.cleaned_data.get("apps") or []]
                    if form.cleaned_data.get("limit_apps")
                    else []
                )
                McpClientConsent.objects.update_or_create(
                    user=self.request.user,
                    client_id=form.cleaned_data["client_id"],
                    defaults={"app_uuids": apps, "scopes": " ".join(granted)},
                )
        return super().form_valid(form)
