import json

from collections.abc import Mapping

from django.http import QueryDict


def _clean_auth_config(raw, current):
    """
    Returns the user's stored auth_config with only the two-factor choice replaced.
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise ValueError("auth_config is not valid JSON")
    if (
        not isinstance(raw, Mapping)
        or set(raw) != {"two_factor_auth"}
        or not isinstance(raw["two_factor_auth"], Mapping)
        or set(raw["two_factor_auth"]) != {"required"}
        or not isinstance(raw["two_factor_auth"]["required"], bool)
    ):
        raise ValueError("Only two_factor_auth.required can be changed in auth_config")
    current = current or {}
    return {
        **current,
        "two_factor_auth": {
            **(current.get("two_factor_auth") or {}),
            "required": raw["two_factor_auth"]["required"],
        },
    }


def update_own_account(request, allowed_fields):
    """
    Applies an update that users make to their own account.

    Only `allowed_fields` are saved. Other fields are ignored, since forms may send
    the whole profile back.
    """
    data = request.data
    if not isinstance(data, Mapping) and not hasattr(data, "getlist"):
        return {"success": False, "message": "Invalid request"}

    update = QueryDict(mutable=True)
    if "name" in allowed_fields and data.get("name"):
        update["name"] = data["name"]
    if "auth_config" in allowed_fields and data.get("auth_config"):
        try:
            auth_config = _clean_auth_config(
                data["auth_config"], request.user.auth_config
            )
        except ValueError as e:
            return {"success": False, "message": str(e)}
        update["auth_config"] = json.dumps(auth_config)

    profile_pic = (
        request.FILES.get("profile_pic") if "profile_pic" in allowed_fields else None
    )
    return request.user.update_user(update, profile_image=profile_pic)
