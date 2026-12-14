from allauth.account.signals import user_logged_in as allauth_user_logged_in

from django.contrib.auth.signals import user_logged_in

from .concurrent_sessions import enforce_max_concurrent_sessions


def user_logged_in_handler(sender, request, user, **kwargs):
    """
    Set the selected role id in the request session when a user logs in
    """
    if request.tenant.tenant_type == "app":
        selected_role_id = getattr(request, "selected_role_id", None)
        if selected_role_id:
            request.session["role_id"] = selected_role_id


def enforce_max_concurrent_sessions_handler(sender, request, user, **kwargs):
    """
    End the user's oldest sessions and tokens when a completed login takes them
    over the app's max_concurrent_sessions. allauth sends this signal once the
    whole login flow (incl. MFA and role selection) is done, after any access
    token for an app client has been issued.
    """
    if request.tenant.tenant_type == "app":
        enforce_max_concurrent_sessions(request, user)


# Connect the signal
user_logged_in.connect(user_logged_in_handler)
allauth_user_logged_in.connect(enforce_max_concurrent_sessions_handler)
