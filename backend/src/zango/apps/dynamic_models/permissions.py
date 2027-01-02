from django.core import signing

from zango.apps.shared.platformauth.models import PlatformUserModel


# Access tokens for the package pages of one app
PLATFORM_ACCESS_TOKEN_SALT = "zango.platform-user.app-access"
PLATFORM_ACCESS_TOKEN_MAX_AGE = 1800


def make_platform_access_token(user_id, tenant):
    return signing.dumps(
        {"user_id": user_id, "tenant_id": tenant.id}, salt=PLATFORM_ACCESS_TOKEN_SALT
    )


def get_platform_user(request):
    try:
        payload = signing.loads(
            request.GET.get("token", None),
            salt=PLATFORM_ACCESS_TOKEN_SALT,
            max_age=PLATFORM_ACCESS_TOKEN_MAX_AGE,
        )
        if payload["tenant_id"] != request.tenant.id:
            return None
        return PlatformUserModel.objects.get(id=payload["user_id"])
    except Exception:
        return None


def is_platform_user(request):
    try:
        user = get_platform_user(request)
        tenant_id = request.tenant.id
        if user.is_active:
            if user.is_superadmin:
                return True
            if user.apps.filter(id=tenant_id):
                return True
        return False
    except Exception:
        return False
