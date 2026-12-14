"""Enforce ``session_policy.max_concurrent_sessions`` when an app user logs in.

A user's logins are their sessions, tracked per tenant by allauth's
``UserSession`` (session key -> user), and their Knox access tokens. An app
(mobile) login creates both a session (its allauth session token) and an access
token, so the token's digest is stored on that session's ``UserSession.data``
and the pair counts as one login.

When a login takes the user over the limit, the login goes through and the
user's oldest other logins are ended until they are back at the limit.
"""

from django.db.models import Q
from django.utils import timezone

from zango.core.utils import get_app_max_concurrent_sessions


AUTH_TOKEN_DATA_KEY = "zango_auth_token"


def _is_app_client(request):
    from allauth.headless.constants import Client

    headless = getattr(getattr(request, "allauth", None), "headless", None)
    return getattr(headless, "client", None) == Client.APP


def enforce_max_concurrent_sessions(request, user):
    limit = get_app_max_concurrent_sessions(request=request, user=user)
    if limit is None:
        return

    from allauth.usersessions.models import UserSession

    # Record the new login before counting. The session is saved first because
    # allauth.usersessions purges rows whose stored session has no logged-in user,
    # and Django would otherwise only save it when the response goes out.
    request.session.save()
    UserSession.objects.create_from_request(request)
    current = UserSession.objects.get(session_key=request.session.session_key)

    if _is_app_client(request):
        # The access token this login has just been issued.
        token = user.auth_token_set.order_by("-created").first()
        if token:
            current.data[AUTH_TOKEN_DATA_KEY] = token.digest
            current.save(update_fields=["data"])

    live_tokens = {
        token.digest: token
        for token in user.auth_token_set.filter(
            Q(expiry__isnull=True) | Q(expiry__gt=timezone.now())
        )
    }
    # (started_at, session, token) for every login other than this one.
    other_logins = []
    for session in UserSession.objects.purge_and_list(user):
        token = live_tokens.pop(session.data.get(AUTH_TOKEN_DATA_KEY), None)
        if session.pk != current.pk:
            other_logins.append((session.created_at, session, token))
    other_logins += [(token.created, None, token) for token in live_tokens.values()]

    other_logins.sort(key=lambda login: login[0])
    excess = len(other_logins) + 1 - limit
    for _, session, token in other_logins[: max(excess, 0)]:
        if token:
            token.delete()
        if session:
            session.end()
