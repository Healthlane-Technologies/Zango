"""
Tests for ``session_policy.max_concurrent_sessions``.

  a) get_app_max_concurrent_sessions -- resolution (get_auth_priority mocked)
  b) enforcement on login -- web sessions and app tokens counted together, the
     oldest ended first. Logins are simulated by sending allauth's
     ``user_logged_in`` signal, so allauth.usersessions' own receiver runs too.
"""

from copy import deepcopy
from datetime import timedelta
from importlib import import_module
from types import SimpleNamespace
from unittest import mock

from allauth.account.signals import user_logged_in
from allauth.headless.constants import Client
from allauth.usersessions.models import UserSession

from django.conf import settings
from django.contrib.auth import login
from django.test import SimpleTestCase
from django.utils import timezone

from zango.apps.appauth.models import AppUserAuthToken, AppUserModel, UserRoleModel
from zango.apps.shared.tenancy.schema import DEFAULT_AUTH_CONFIG
from zango.core import utils
from zango.middleware.request import _request_local
from zango.test.cases import ZangoAppBaseTestCase
from zango.test.client import ZangoRequestFactory


# ─── a) get_app_max_concurrent_sessions: resolution ──────────────────────────


def _resolve(session_policy):
    with mock.patch.object(utils, "get_auth_priority", return_value=session_policy):
        return utils.get_app_max_concurrent_sessions()


class GetAppMaxConcurrentSessionsTest(SimpleTestCase):
    def test_positive_limit_is_used(self):
        self.assertEqual(_resolve({"max_concurrent_sessions": 3}), 3)

    def test_absent_means_no_limit(self):
        self.assertIsNone(_resolve({}))
        self.assertIsNone(_resolve(None))
        self.assertIsNone(_resolve({"max_concurrent_sessions": None}))

    def test_zero_means_no_limit(self):
        self.assertIsNone(_resolve({"max_concurrent_sessions": 0}))

    def test_invalid_values_mean_no_limit(self):
        for value in ["", "2", -1, True, 1.5]:
            with self.subTest(value=value):
                self.assertIsNone(_resolve({"max_concurrent_sessions": value}))

    def test_resolves_session_policy_with_auth_precedence(self):
        user, role, tenant = object(), object(), object()
        with mock.patch.object(
            utils, "get_auth_priority", return_value={}
        ) as get_auth_priority:
            utils.get_app_max_concurrent_sessions(
                user=user, user_role=role, tenant=tenant
            )
        get_auth_priority.assert_called_once_with(
            policy="session_policy",
            request=None,
            user=user,
            user_role=role,
            tenant=tenant,
        )


# ─── b) enforcement on login ─────────────────────────────────────────────────

SessionStore = import_module(settings.SESSION_ENGINE).SessionStore
BACKEND = "zango.apps.appauth.auth_backend.AppUserModelBackend"


class MaxConcurrentSessionsTest(ZangoAppBaseTestCase):
    initialize_workspace = True

    @classmethod
    def get_test_module_path(cls):
        return "apps/appauth/test_max_concurrent_sessions"

    def setUp(self):
        # Don't resolve auth config from a request an earlier test left behind.
        _request_local.__dict__.clear()
        self.role = UserRoleModel.objects.create(name="session_limit_user")
        result = AppUserModel.create_user(
            name="Jane Doe",
            email="session_limit_user@example.com",
            mobile="0000000001",
            password="#Testpass123",
            role_ids=[self.role.id],
            require_verification=False,
            force_password_reset=False,
        )
        if not result["success"]:
            raise Exception(result["message"])
        self.user = result["app_user"]
        self.base_time = timezone.now() - timedelta(hours=1)
        self.logins = 0
        self.set_tenant_limit(None)

    def tearDown(self):
        self.tenant.auth_config = DEFAULT_AUTH_CONFIG

    def set_tenant_limit(self, limit):
        auth_config = deepcopy(DEFAULT_AUTH_CONFIG)
        if limit is not None:
            auth_config["session_policy"] = {"max_concurrent_sessions": limit}
        self.tenant.auth_config = auth_config

    def _started_at(self):
        # Give every login a distinct, increasing start time.
        self.logins += 1
        return self.base_time + timedelta(minutes=self.logins)

    def login(self, client=Client.BROWSER):
        """Simulate a completed allauth login and return its session key."""
        request = ZangoRequestFactory(self.tenant).post(
            "/", REMOTE_ADDR="127.0.0.1", HTTP_USER_AGENT="test-agent"
        )
        request.session = SessionStore()
        request.session["role_id"] = self.role.id
        request.allauth = SimpleNamespace(headless=SimpleNamespace(client=client))
        login(request, self.user, backend=BACKEND)
        token = None
        if client == Client.APP:
            # allauth issues the access token before sending user_logged_in.
            token, _ = self.user.generate_auth_token(role=self.role)
        user_logged_in.send(sender=AppUserModel, request=request, user=self.user)
        request.session.save()

        started_at = self._started_at()
        UserSession.objects.filter(session_key=request.session.session_key).update(
            created_at=started_at
        )
        if token:
            AppUserAuthToken.objects.filter(pk=token.pk).update(created=started_at)
        return request.session.session_key

    def create_token(self):
        """A token with no session of its own (e.g. issued by an older login)."""
        token, _ = AppUserAuthToken.objects.create(user=self.user, expiry=None)
        AppUserAuthToken.objects.filter(pk=token.pk).update(created=self._started_at())
        return token

    def assertSessionActive(self, session_key):
        self.assertTrue(SessionStore().exists(session_key))
        self.assertTrue(UserSession.objects.filter(session_key=session_key).exists())

    def assertSessionEnded(self, session_key):
        self.assertFalse(SessionStore().exists(session_key))
        self.assertFalse(UserSession.objects.filter(session_key=session_key).exists())

    def test_no_limit_keeps_all_sessions(self):
        for limit in [None, 0]:
            with self.subTest(limit=limit):
                self.set_tenant_limit(limit)
                keys = [self.login() for _ in range(3)]
                for key in keys:
                    self.assertSessionActive(key)

    def test_oldest_web_sessions_are_ended(self):
        self.set_tenant_limit(2)
        first, second, third = self.login(), self.login(), self.login()

        self.assertSessionEnded(first)
        self.assertSessionActive(second)
        self.assertSessionActive(third)

        fourth = self.login()
        self.assertSessionEnded(second)
        self.assertSessionActive(third)
        self.assertSessionActive(fourth)

    def test_app_login_counts_once(self):
        self.set_tenant_limit(2)
        web = self.login()
        app = self.login(client=Client.APP)
        self.assertSessionActive(web)
        self.assertSessionActive(app)

        latest = self.login()
        self.assertSessionEnded(web)
        self.assertSessionActive(app)
        self.assertSessionActive(latest)
        self.assertTrue(self.user.auth_token_set.exists())

    def test_ending_app_login_deletes_its_token(self):
        self.set_tenant_limit(1)
        app = self.login(client=Client.APP)
        self.assertEqual(self.user.auth_token_set.count(), 1)

        web = self.login()
        self.assertSessionEnded(app)
        self.assertFalse(self.user.auth_token_set.exists())
        self.assertSessionActive(web)

    def test_tokens_and_sessions_share_the_limit(self):
        self.set_tenant_limit(2)
        token = self.create_token()
        first = self.login()
        self.assertTrue(AppUserAuthToken.objects.filter(pk=token.pk).exists())

        second = self.login()
        self.assertFalse(AppUserAuthToken.objects.filter(pk=token.pk).exists())
        self.assertSessionActive(first)
        self.assertSessionActive(second)

    def test_expired_tokens_are_not_counted(self):
        self.set_tenant_limit(2)
        token = self.create_token()
        AppUserAuthToken.objects.filter(pk=token.pk).update(
            expiry=timezone.now() - timedelta(minutes=1)
        )
        first, second = self.login(), self.login()
        self.assertSessionActive(first)
        self.assertSessionActive(second)

    def test_role_limit_overrides_tenant(self):
        self.set_tenant_limit(5)
        self.role.auth_config = {"session_policy": {"max_concurrent_sessions": 1}}
        self.role.save()

        first, second = self.login(), self.login()
        self.assertSessionEnded(first)
        self.assertSessionActive(second)
