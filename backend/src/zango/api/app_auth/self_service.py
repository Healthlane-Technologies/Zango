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

    Returns an error message when the request has fields outside `allowed_fields`.
    """
    data = request.data
    if not isinstance(data, Mapping) and not hasattr(data, "getlist"):
        return {"success": False, "message": "Invalid request"}

    # Forms may send the whole profile back, so unchanged values are fine
    unchanged = {
        field
        for field in ("email", "mobile")
        if field in data and str(data[field]) == str(getattr(request.user, field) or "")
    }
    refused = sorted(
        set(data) - set(allowed_fields) - unchanged - {"csrfmiddlewaretoken"}
    )
    if refused:
        return {
            "success": False,
            "message": f"These fields cannot be changed here: {', '.join(refused)}",
        }

    update = QueryDict(mutable=True)
    if data.get("name"):
        update["name"] = data["name"]
    if data.get("auth_config"):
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
