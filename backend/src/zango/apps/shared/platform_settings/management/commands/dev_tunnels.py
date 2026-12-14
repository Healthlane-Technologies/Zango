"""Local development only: give the platform and each new app a public https name.

    manage.py dev_tunnels                    # the platform + every app launched from now on
    manage.py dev_tunnels --app leave_desk   # also an app that already exists
    manage.py dev_tunnels --release          # drop every tunnel name and exit

Each one gets its own Cloudflare quick tunnel (``cloudflared``, no account
needed) to the local server, and its random ``*.trycloudflare.com`` name is
added to the tenant as an extra, non-primary domain. The app's own domain stays
primary: the build agent reaches the app through it on this machine. MCP hands
out the tunnel name instead (``AGENT_MODE_MCP_APP_DOMAIN_SUFFIXES``), so an
agent somewhere else, such as claude.ai, gets a link that opens.

Quick tunnels get a new name every time they start. Names left by an earlier
run mark which apps to tunnel again; they are replaced on the next start.

Needs ``SECURE_PROXY_SSL_HEADER=HTTP_X_FORWARDED_PROTO,https`` so Django knows
the tunnel served https (sign-in URLs, CSRF origin checks).
"""

from __future__ import annotations

import re
import shutil
import signal
import subprocess
import threading

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone


SUFFIX = "trycloudflare.com"
URL_RE = re.compile(r"https://([a-z0-9-]+\.trycloudflare\.com)")
START_TIMEOUT = 60


class Tunnel:
    """One ``cloudflared`` quick tunnel and the hostname it was given."""

    def __init__(self, port: int):
        self.host = ""
        self.ready = threading.Event()
        self.proc = subprocess.Popen(
            [
                shutil.which("cloudflared"),
                "tunnel",
                "--no-autoupdate",
                "--url",
                f"http://localhost:{port}",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        # Keep draining, or a full pipe would stall cloudflared.
        for line in self.proc.stdout:
            if not self.host:
                match = URL_RE.search(line)
                if match and match.group(1) != "api.trycloudflare.com":
                    self.host = match.group(1)
                    self.ready.set()
        self.ready.set()

    def alive(self) -> bool:
        return self.proc.poll() is None

    def stop(self):
        if self.alive():
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


class Command(BaseCommand):
    help = "Local development: public https names for the platform and new apps (Cloudflare quick tunnels)."

    def add_arguments(self, parser):
        parser.add_argument("--port", type=int, default=8000)
        parser.add_argument(
            "--app",
            action="append",
            default=[],
            help="An existing app to tunnel as well (its name). Repeatable.",
        )
        parser.add_argument(
            "--no-platform",
            action="store_true",
            help="Do not tunnel the platform itself (the console, sign-in and /mcp).",
        )
        parser.add_argument("--interval", type=int, default=5)
        parser.add_argument(
            "--release",
            action="store_true",
            help="Remove every tunnel name from every app and exit.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Run even though ENV is not dev.",
        )

    # -- database ---------------------------------------------------------

    @staticmethod
    def _domains():
        from zango.apps.shared.tenancy.models import Domain

        return Domain.objects.filter(domain__endswith="." + SUFFIX)

    def _attach(self, tenant, host: str):
        from django.db import transaction

        from zango.apps.shared.tenancy.models import Domain

        with transaction.atomic():
            self._domains().filter(tenant=tenant).delete()
            Domain.objects.create(domain=host, tenant=tenant, is_primary=False)

    # -- main -------------------------------------------------------------

    def handle(self, *args, **opts):
        from zango.apps.shared.tenancy.models import TenantModel

        if opts["release"]:
            count, _ = self._domains().delete()
            self.stdout.write(f"Removed {count} tunnel name(s).")
            return

        if getattr(settings, "ENV", "") != "dev" and not opts["force"]:
            raise CommandError(
                "dev_tunnels exposes this server to the internet; it is for local "
                "development only (ENV=dev). Use --force to run it anyway."
            )
        if not shutil.which("cloudflared"):
            raise CommandError(
                "cloudflared is not installed (macOS: brew install cloudflared)."
            )
        proxy = tuple(getattr(settings, "SECURE_PROXY_SSL_HEADER", None) or ())
        if proxy != ("HTTP_X_FORWARDED_PROTO", "https"):
            self.stderr.write(
                self.style.WARNING(
                    "SECURE_PROXY_SSL_HEADER is not HTTP_X_FORWARDED_PROTO,https: "
                    "sign-in through the tunnels will hand out http:// URLs."
                )
            )
        if getattr(settings, "AGENT_MODE_MCP_BASE_URL", ""):
            self.stderr.write(
                self.style.WARNING(
                    "AGENT_MODE_MCP_BASE_URL is set; MCP will keep advertising "
                    f"{settings.AGENT_MODE_MCP_BASE_URL} instead of the tunnel."
                )
            )

        started_at = timezone.now()
        wanted: dict[int, object] = {}  # tenant id -> tenant

        if not opts["no_platform"]:
            for tenant in TenantModel.objects.filter(tenant_type="shared"):
                wanted[tenant.id] = tenant
        # Names from an earlier run: those apps are tunnelled again.
        for tenant in TenantModel.objects.filter(
            id__in=self._domains().values("tenant_id")
        ):
            if tenant.tenant_type != "shared" or not opts["no_platform"]:
                wanted[tenant.id] = tenant
        for name in opts["app"]:
            tenant = TenantModel.objects.filter(name=name).first()
            if tenant is None:
                raise CommandError(f"No app named {name!r}.")
            wanted[tenant.id] = tenant

        tunnels: dict[int, Tunnel] = {}
        stopping = threading.Event()

        def _stop(*_):
            stopping.set()

        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)

        self.stdout.write(
            f"Tunnelling to localhost:{opts['port']}; new apps are picked up "
            f"every {opts['interval']}s. Ctrl-C to stop."
        )
        try:
            while not stopping.is_set():
                for tenant in TenantModel.objects.filter(
                    tenant_type="app", created_at__gte=started_at
                ).exclude(id__in=list(wanted)):
                    wanted[tenant.id] = tenant

                for tenant_id, tenant in list(wanted.items()):
                    if stopping.is_set():
                        break
                    current = tunnels.get(tenant_id)
                    if current is not None and current.alive():
                        continue
                    if current is not None:
                        self.stderr.write(
                            f"Tunnel for {tenant.name} stopped; starting a new one."
                        )
                    self._open(tenant, tunnels, opts["port"])

                stopping.wait(opts["interval"])
        finally:
            for tunnel in tunnels.values():
                tunnel.stop()
            self.stdout.write(
                "Tunnels closed. Their names stay on the apps and are replaced "
                "on the next start (--release removes them)."
            )

    def _open(self, tenant, tunnels, port):
        tunnel = Tunnel(port)
        tunnels[tenant.id] = tunnel
        if not tunnel.ready.wait(START_TIMEOUT) or not tunnel.host:
            tunnel.stop()
            self.stderr.write(
                self.style.ERROR(
                    f"No tunnel for {tenant.name} (Cloudflare may be rate limiting "
                    "quick tunnels); trying again shortly."
                )
            )
            return
        self._attach(tenant, tunnel.host)
        url = f"https://{tunnel.host}"
        if tenant.tenant_type == "shared":
            self.stdout.write(self.style.SUCCESS(f"platform  {url}   MCP: {url}/mcp"))
        else:
            self.stdout.write(self.style.SUCCESS(f"{tenant.name}  {url}"))
