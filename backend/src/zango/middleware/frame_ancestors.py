"""Content-Security-Policy ``frame-ancestors`` alongside X-Frame-Options.

X-Frame-Options only knows DENY and SAMEORIGIN, but the App Panel (served on
the platform domain) frames pages from app domains, e.g. the package
configuration modal. Browsers obey ``frame-ancestors`` over X-Frame-Options,
so this allows ``'self'`` plus the platform domain, or ``'none'`` when framing
is denied. Older browsers still fall back to X-Frame-Options.
"""

import logging

from django.conf import settings
from django.core.cache import cache

from zango.core.utils import get_current_request_url


logger = logging.getLogger(__name__)

PLATFORM_DOMAIN_CACHE_KEY = "zango:platform_domain"
PLATFORM_DOMAIN_CACHE_TIMEOUT = 300


def get_platform_domain():
    """Primary domain of the public tenant, i.e. where the App Panel lives."""
    domain = cache.get(PLATFORM_DOMAIN_CACHE_KEY)
    if domain is None:
        from zango.apps.shared.tenancy.models import Domain

        obj = Domain.objects.filter(
            tenant__schema_name="public", is_primary=True
        ).first()
        domain = obj.domain if obj else ""
        cache.set(PLATFORM_DOMAIN_CACHE_KEY, domain, PLATFORM_DOMAIN_CACHE_TIMEOUT)
    return domain


class FrameAncestorsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if getattr(response, "xframe_options_exempt", False):
            return response

        csp = response.get("Content-Security-Policy", "")
        if "frame-ancestors" in csp:
            return response

        directive = f"frame-ancestors {self.get_sources(request, response)}"
        csp = csp.strip().rstrip(";")
        response["Content-Security-Policy"] = (
            f"{csp}; {directive}" if csp else directive
        )
        return response

    def get_sources(self, request, response):
        x_frame_options = response.get("X-Frame-Options") or settings.X_FRAME_OPTIONS
        if x_frame_options.upper() == "DENY":
            return "'none'"

        sources = ["'self'"]
        try:
            domain = get_platform_domain()
            if domain:
                sources.append(get_current_request_url(request, domain=domain))
        except Exception:
            # Keep serving (e.g. health checks while the DB or cache is down)
            # with same-origin framing only.
            logger.warning("Could not resolve platform domain for frame-ancestors")
        return " ".join(sources)
