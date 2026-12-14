"""Manage OAuth clients for Agent Mode over MCP.

    # A Slack bot (or any server-side app) where each person connects their own account:
    manage.py agent_mode_mcp_client register --name "Slack bot" \
        --redirect-uri https://bot.example.com/oauth/zango/callback

    # A job with no person behind it, acting as a service user:
    manage.py agent_mode_mcp_client register --name "Nightly orchestrator" \
        --client-credentials --user svc-orchestrator@example.com \
        --scopes "apps:read apps:create requirements:write" --apps <app-uuid> ...

    # A token for local scripts, without a browser:
    manage.py agent_mode_mcp_client token --user admin@zelthy.com [--client-id …] [--hours 8]

    manage.py agent_mode_mcp_client list
    manage.py agent_mode_mcp_client revoke --client-id …
"""

from __future__ import annotations

import secrets

from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone


class Command(BaseCommand):
    help = "Register, list and revoke Agent Mode MCP OAuth clients; issue dev tokens."

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)

        reg = sub.add_parser("register", help="Register a client by hand.")
        reg.add_argument("--name", required=True)
        reg.add_argument("--redirect-uri", action="append", default=[])
        reg.add_argument("--public", action="store_true", help="No secret (PKCE only).")
        reg.add_argument("--client-credentials", action="store_true")
        reg.add_argument("--user", help="Service user email (client credentials).")
        reg.add_argument(
            "--scopes", default="", help="Space-separated (client credentials)."
        )
        reg.add_argument(
            "--apps", nargs="*", default=[], help="Limit to these app ids."
        )

        tok = sub.add_parser(
            "token", help="Issue an access token for a user (local scripts)."
        )
        tok.add_argument("--user", required=True)
        tok.add_argument("--client-id", default="")
        tok.add_argument("--scopes", default="")
        tok.add_argument("--hours", type=int, default=8)

        sub.add_parser("list", help="List clients.")

        rev = sub.add_parser("revoke", help="Delete a client and every token it holds.")
        rev.add_argument("--client-id", required=True)

    def handle(self, *args, **opts):
        getattr(self, f"_{opts['action']}")(opts)

    # -- helpers ------------------------------------------------------------

    def _user(self, email):
        from zango.apps.shared.platformauth.models import PlatformUserModel

        platform_user = (
            PlatformUserModel.objects.select_related("user")
            .filter(email__iexact=email)
            .first()
        )
        if platform_user is None or not platform_user.is_active:
            raise CommandError(f"No active platform user {email}.")
        return platform_user.user

    def _scopes(self, raw):
        from zango.apps.agent_mode.mcp import config

        scopes = raw.split() if raw else list(config.DEFAULT_SCOPES)
        bad = [s for s in scopes if s not in config.ALL_SCOPES]
        if bad:
            raise CommandError(
                f"Unknown scope(s): {' '.join(bad)}. Known: {' '.join(config.ALL_SCOPES)}"
            )
        return scopes

    # -- actions ------------------------------------------------------------

    def _register(self, opts):
        from oauth2_provider.models import get_application_model

        from zango.apps.shared.agent_mode.models import (
            McpClientConsent,
            McpRegisteredClient,
        )

        Application = get_application_model()
        if opts["client_credentials"]:
            if not opts["user"]:
                raise CommandError(
                    "--client-credentials needs --user (the service user)."
                )
            user = self._user(opts["user"])
            grant = Application.GRANT_CLIENT_CREDENTIALS
            client_type = Application.CLIENT_CONFIDENTIAL
        else:
            if not opts["redirect_uri"]:
                raise CommandError(
                    "Give --redirect-uri (where people return after approving)."
                )
            user = None
            grant = Application.GRANT_AUTHORIZATION_CODE
            client_type = (
                Application.CLIENT_PUBLIC
                if opts["public"]
                else Application.CLIENT_CONFIDENTIAL
            )

        secret = (
            ""
            if client_type == Application.CLIENT_PUBLIC
            else secrets.token_urlsafe(48)
        )
        app = Application(
            name=opts["name"],
            user=user,
            client_type=client_type,
            authorization_grant_type=grant,
            redirect_uris=" ".join(opts["redirect_uri"]),
            skip_authorization=False,
            algorithm="",
        )
        if secret:
            app.client_secret = secret
        app.save()
        McpRegisteredClient.objects.create(
            client_id=app.client_id, dynamic=False, software="manual"
        )
        if user is not None:
            McpClientConsent.objects.update_or_create(
                user=user,
                client_id=app.client_id,
                defaults={
                    "scopes": " ".join(self._scopes(opts["scopes"])),
                    "app_uuids": list(opts["apps"]),
                },
            )

        self.stdout.write(self.style.SUCCESS(f"Registered {app.name}"))
        self.stdout.write(f"client_id:     {app.client_id}")
        if secret:
            self.stdout.write(f"client_secret: {secret}   (shown once; store it now)")
        if user is not None:
            self.stdout.write(
                f"acts as:       {opts['user']}  scopes: {' '.join(self._scopes(opts['scopes']))}"
            )

    def _token(self, opts):
        from oauth2_provider.models import get_access_token_model, get_application_model

        from zango.apps.shared.agent_mode.models import McpRegisteredClient

        user = self._user(opts["user"])
        Application = get_application_model()
        if opts["client_id"]:
            app = Application.objects.filter(client_id=opts["client_id"]).first()
            if app is None:
                raise CommandError("No such client.")
        else:
            app, created = Application.objects.get_or_create(
                name="Local scripts (agent_mode_mcp_client token)",
                defaults={
                    "client_type": Application.CLIENT_CONFIDENTIAL,
                    "authorization_grant_type": Application.GRANT_CLIENT_CREDENTIALS,
                    "user": None,
                    "algorithm": "",
                },
            )
            if created:
                McpRegisteredClient.objects.create(
                    client_id=app.client_id, dynamic=False, software="dev-token"
                )
        scopes = self._scopes(opts["scopes"])
        token = secrets.token_urlsafe(40)
        get_access_token_model().objects.create(
            user=user,
            application=app,
            token=token,
            scope=" ".join(scopes),
            expires=timezone.now() + timedelta(hours=max(1, opts["hours"])),
        )
        self.stdout.write(
            self.style.SUCCESS(f"Access token for {opts['user']} ({' '.join(scopes)}):")
        )
        self.stdout.write(token)
        self.stdout.write(
            f"Expires in {opts['hours']} h. Send it as: Authorization: Bearer <token>"
        )

    def _list(self, opts):
        from oauth2_provider.models import get_access_token_model, get_application_model

        from zango.apps.shared.agent_mode.models import McpRegisteredClient

        info = {c.client_id: c for c in McpRegisteredClient.objects.all()}
        tokens = get_access_token_model().objects.filter(expires__gt=timezone.now())
        for app in get_application_model().objects.order_by("-created"):
            meta = info.get(app.client_id)
            live = tokens.filter(application=app).count()
            kind = "self-registered" if meta and meta.dynamic else "manual"
            self.stdout.write(
                f"{app.client_id}  {app.name!r}  {app.client_type}/{app.authorization_grant_type}  "
                f"{kind}  live tokens: {live}"
            )

    def _revoke(self, opts):
        from oauth2_provider.models import get_application_model

        from zango.apps.shared.agent_mode.models import (
            McpClientConsent,
            McpRegisteredClient,
        )

        app = (
            get_application_model().objects.filter(client_id=opts["client_id"]).first()
        )
        if app is None:
            raise CommandError("No such client.")
        name = app.name
        app.delete()  # cascades to its grants and tokens
        McpClientConsent.objects.filter(client_id=opts["client_id"]).delete()
        McpRegisteredClient.objects.filter(client_id=opts["client_id"]).delete()
        self.stdout.write(self.style.SUCCESS(f"Revoked {name} and all its tokens."))
