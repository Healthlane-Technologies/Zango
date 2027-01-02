import json

from types import SimpleNamespace
from unittest import mock

from allauth.account.internal.flows.login_by_code import LoginCodeVerificationProcess
from allauth.core import context

from django.core.cache import cache
from django.test import RequestFactory, override_settings
from django.utils import timezone

from zango.api.app_auth.flows.v1.mfa import MFAVerifyViewAPIV1
from zango.apps.appauth.models import AppUserModel, OTPCode, UserRoleModel
from zango.test.cases import ZangoAppBaseTestCase


LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


class CodeAttemptsTest(ZangoAppBaseTestCase):
    initialize_workspace = True

    @classmethod
    def get_test_module_path(cls):
        return "apps/appauth/test_code_attempts"

    def setUp(self):
        # The tenant test base class skips class level settings, and the default
        # cache is the Redis of the machine
        override = override_settings(CACHES=LOCMEM)
        override.enable()
        self.addCleanup(override.disable)
        cache.clear()
        role = UserRoleModel.objects.create(name="code_attempts_user")
        self.users = []
        for n in (1, 2):
            result = AppUserModel.create_user(
                name=f"User {n}",
                email=f"code_attempts_{n}@example.com",
                mobile=f"+91987654322{n}",
                password="#Testpass123",  # pragma: allowlist secret
                role_ids=[role.id],
                require_verification=False,
                force_password_reset=False,
            )
            self.assertTrue(result["success"], result["message"])
            self.users.append(result["app_user"])
            OTPCode.objects.create(
                user=result["app_user"],
                code=f"12345{n}",
                otp_type="two_factor_auth",
                expires_at=timezone.now() + timezone.timedelta(minutes=5),
            )

    def verify(self, user, code):
        request = RequestFactory().post(
            "/", json.dumps({"code": code}), content_type="application/json"
        )
        request.session = {}
        request.allauth = SimpleNamespace(headless=SimpleNamespace(client="browser"))
        stage = SimpleNamespace(login=SimpleNamespace(user=user), exit=mock.Mock())
        view = MFAVerifyViewAPIV1()
        view.setup(request)
        view.stage = stage
        with context.request_context(request):
            return view.handle_input({"code": code})

    def test_two_factor_code_is_blocked_after_five_wrong_tries(self):
        user, other = self.users
        for _ in range(5):
            self.assertEqual(self.verify(user, "000000").status_code, 400)
        blocked = self.verify(user, "123451")
        self.assertEqual(blocked.status_code, 429)
        self.assertFalse(OTPCode.objects.get(user=user).is_used)
        # Another user is not affected
        self.assertIsNone(self.verify(other, "123452"))

    def test_right_two_factor_code_passes_after_a_wrong_try(self):
        user = self.users[0]
        self.assertEqual(self.verify(user, "000000").status_code, 400)
        self.assertIsNone(self.verify(user, "123451"))

    def test_login_code_is_cancelled_after_five_wrong_tries(self):
        stage = mock.Mock()
        process = LoginCodeVerificationProcess(stage=stage)
        process.state = {"failed_attempts": 0}
        with (
            mock.patch.object(process, "persist"),
            mock.patch.object(process, "abort") as abort,
        ):
            results = [process.record_invalid_attempt() for _ in range(5)]
        self.assertEqual(results, [True, True, True, True, False])
        abort.assert_called_once()
