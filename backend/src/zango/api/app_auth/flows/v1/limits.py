import ipaddress
import json

from allauth.core.internal import ratelimit

from django.conf import settings
from django.db import connection
from django.http import HttpResponse


def _parse_ip(value):
    value = value.strip()
    if value.count(":") == 1:
        # IPv4 with a port
        value = value.split(":")[0]
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


def get_client_address(request):
    """
    Returns the last public address of X-Forwarded-For.

    Each proxy adds the address it was called from to the end, and our own proxies
    have private addresses.
    """
    addresses = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")
    for value in reversed(addresses):
        ip = _parse_ip(value)
        if ip and ip.is_global:
            return str(ip)
    return addresses[0].strip() or request.META.get("REMOTE_ADDR", "")


def check_code_request_limit(request, user, otp_type):
    """
    Counts a request for a new code. Returns a 429 response when the user has asked
    for too many codes of this type, else None.
    """
    action = f"zango_code_request_{otp_type}"
    if ratelimit.consume(
        request,
        action=action,
        config={action: settings.CODE_REQUEST_RATE_LIMIT},
        key=f"{connection.schema_name}:{user.pk}",
        limit_get=True,
    ):
        return None
    resp = {
        "status": 429,
        "errors": [{"message": "Too many codes requested. Please try again later."}],
    }
    return HttpResponse(json.dumps(resp), status=429, content_type="application/json")
