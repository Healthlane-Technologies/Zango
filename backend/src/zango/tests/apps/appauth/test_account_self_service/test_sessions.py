import copy
import json
import tempfile

from unittest import mock

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import RequestFactory, override_settings
from django.utils import timezone

from zango.api.app_auth.flows.v1.limits import get_client_address
from zango.apps.appauth.models import AppUserModel, OTPCode, UserRoleModel, generate_otp
from zango.apps.dynamic_models.workspace.base import Workspace
from zango.test.cases import ZangoAppBaseTestCase
from zango.test.client import ZangoClient


PASSWORD = "#Testpass123"  # pragma: allowlist secret
AUTH = "/api/v1/appauth/"
PROFILE = "/api/v1/profile/"
PAGE = "/login_app/customer/"
LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


class SessionFlowTest(ZangoAppBaseTestCase):
    """Uses the APIs through a logged in session, as the app frontend does."""

    initialize_workspace = True

    @classmethod
    def get_test_module_path(cls):
        return "apps/appauth/test_app_login"

    def setUp(self):
        from zango.middleware.request import _request_local

        _request_local.__dict__.clear()
        # Do not leave the last request for the next tests
        self.addCleanup(_request_local.__dict__.clear)
        # The tenant test base class skips class level settings, and the default
        # cache is the Redis of the machine
        override = override_settings(CACHES=LOCMEM)
        override.enable()
        self.addCleanup(override.disable)
        cache.clear()
        config = copy.deepcopy(self.tenant.auth_config)
        config["login_methods"]["password"]["enabled"] = True
        config["login_methods"]["otp"].update(
            {"enabled": True, "allowed_methods": ["email"]}
        )
        config["two_factor_auth"].update(
            {"required": False, "allowed_methods": ["email", "sms"]}
        )
        self.tenant.auth_config = config
        self.tenant.save()
        self.role = UserRoleModel.objects.create(name="app_login_user")
        self.other_role = UserRoleModel.objects.create(name="session_other")
        result = AppUserModel.create_user(
            name="John Doe",
            email="session@example.com",
            mobile="+919876543211",
            password=PASSWORD,
            role_ids=[self.role.id],
            require_verification=False,
            force_password_reset=False,
        )
        self.assertTrue(result["success"], result["message"])
        self.user = result["app_user"]
        workspace = Workspace(connection.tenant, as_systemuser=True)
        workspace.ready()
        workspace.sync_policies()
        self.client = ZangoClient(self.tenant)

    def post(self, path, **data):
        return self.client.post(
            AUTH + path, data=json.dumps(data), content_type="application/json"
        )

    def password_login(self):
        return self.post("login/", email=self.user.email, password=PASSWORD)

    def reload(self):
        return AppUserModel.objects.get(pk=self.user.pk)

    def request_code(self):
        with mock.patch("zango.apps.appauth.tasks.send_email.delay") as send:
            response = self.post("login/code/request/", email=self.user.email)
        self.assertEqual(response.status_code, 401, response.content)
        self.assertTrue(send.called)
        return OTPCode.objects.get(user=self.user, otp_type="login_code").code

    def put_form(self, path, **data):
        from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart

        return self.client.put(
            path, encode_multipart(BOUNDARY, data), content_type=MULTIPART_CONTENT
        )

    def test_profile(self):
        self.assertEqual(self.password_login().status_code, 200)
        self.assertEqual(self.put_form(PROFILE, name="Jane").status_code, 200)
        self.assertEqual(self.reload().name, "Jane")
        for field, value in (
            ("roles", self.other_role.id),
            ("password", "#Otherpass123"),
            ("email", "other@example.com"),
            ("mobile", "+919876543299"),
            ("is_active", "false"),
        ):
            with self.subTest(field=field):
                self.assertEqual(
                    self.put_form(PROFILE, **{field: value}).status_code, 200
                )
        user = self.reload()
        self.assertEqual([r.id for r in user.roles.all()], [self.role.id])
        self.assertTrue(user.check_password(PASSWORD))
        self.assertEqual(user.email, "session@example.com")
        self.assertTrue(user.is_active)

    def test_profile_picture(self):
        self.assertEqual(self.password_login().status_code, 200)
        with (
            tempfile.TemporaryDirectory() as media,
            override_settings(MEDIA_ROOT=media),
        ):
            picture = SimpleUploadedFile("me.png", b"picture", "image/png")
            response = self.put_form(PROFILE, name="Jane", profile_pic=picture)
            self.assertEqual(response.status_code, 200, response.content)
            user = self.reload()
            self.assertEqual(user.name, "Jane")
            self.assertEqual(user.profile_pic.read(), b"picture")
            user.profile_pic.close()

    def test_password_change(self):
        self.assertEqual(self.password_login().status_code, 200)
        response = self.client.put(
            AUTH + "password/change/",
            data=json.dumps(
                {"current_password": PASSWORD, "new_password": "Newpass#12345"}
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(self.reload().check_password("Newpass#12345"))

    def put_config(self, **data):
        return self.client.put(
            AUTH + "config/", data=json.dumps(data), content_type="application/json"
        )

    def test_auth_config(self):
        self.assertEqual(self.password_login().status_code, 200)
        self.assertEqual(self.put_config(app_objects={"1": 999}).status_code, 200)
        self.assertIsNone(self.reload().app_objects)
        for required in (True, False):
            response = self.put_config(
                auth_config={"two_factor_auth": {"required": required}}
            )
            self.assertEqual(response.status_code, 200, response.content)
            config = self.reload().auth_config
            self.assertIs(config["two_factor_auth"]["required"], required)

    def test_login_code(self):
        code = self.request_code()
        self.assertNotEqual(self.post("login/code/confirm/", code="1").status_code, 200)
        self.assertEqual(self.post("login/code/confirm/", code=code).status_code, 200)

    def test_login_code_after_ten_wrong_tries(self):
        code = self.request_code()
        for _ in range(10):
            self.post("login/code/confirm/", code="1")
        self.assertNotEqual(
            self.post("login/code/confirm/", code=code).status_code, 200
        )
        self.assertNotEqual(self.client.get(PROFILE).status_code, 200)

    def assert_locked(self):
        """The page and the login APIs all say that the account is locked."""
        self.assertContains(self.client.get(PAGE), "locked", status_code=403)
        code = generate_otp("login_code", user=self.user)
        for response in (
            self.password_login(),
            self.post("login/code/request/", email=self.user.email),
            self.post("login/code/confirm/", code=code),
        ):
            self.assertEqual(response.status_code, 403, response.content[:300])
            self.assertIn(b"ACCOUNT_LOCKED", response.content)

    def test_account_is_locked_after_wrong_login_codes(self):
        code = self.request_code()
        for _ in range(5):
            response = self.post("login/code/confirm/", code="1")
            self.assertEqual(response.status_code, 400)
        response = self.post("login/code/confirm/", code="1")
        self.assertEqual(response.status_code, 403, response.content[:300])
        response = self.post("login/code/confirm/", code=code)
        self.assertEqual(response.status_code, 403, response.content[:300])
        self.assert_locked()

    def test_right_login_code_on_the_last_try(self):
        code = self.request_code()
        for _ in range(5):
            self.post("login/code/confirm/", code="1")
        self.assertEqual(self.post("login/code/confirm/", code=code).status_code, 200)

    def test_login_code_is_refused_after_wrong_passwords(self):
        code = self.request_code()
        for _ in range(6):
            self.post("login/", email=self.user.email, password="wrong")
        response = self.post("login/code/confirm/", code=code)
        self.assertEqual(response.status_code, 403, response.content[:300])
        self.assert_locked()

    def confirm_from(self, forwarded_for):
        return self.client.post(
            AUTH + "login/code/confirm/",
            data=json.dumps({"code": "1"}),
            content_type="application/json",
            HTTP_X_FORWARDED_FOR=forwarded_for,
        ).status_code

    def test_login_code_limit_with_changing_forwarded_for(self):
        # The load balancer adds the real address, with or without nginx after it
        for real in ("49.36.1.9", "49.36.1.10, 10.0.1.5"):
            with (
                self.subTest(real=real),
                override_settings(LOGIN_CODE_RATE_LIMIT="3/m/key"),
            ):
                statuses = [self.confirm_from(f"8.8.8.{n}, {real}") for n in range(4)]
                self.assertNotIn(429, statuses[:3])
                self.assertEqual(statuses[3], 429)

    def test_login_code_limit_is_separate_for_each_address(self):
        with override_settings(LOGIN_CODE_RATE_LIMIT="1/m/key"):
            statuses = [
                self.confirm_from(f"49.36.1.{n}, 10.0.1.5") for n in (1, 2, 1, 2)
            ]
        self.assertNotIn(429, statuses[:2])
        self.assertEqual(statuses[2:], [429, 429])

    def test_client_ip(self):
        real = "49.36.1.9"
        for forwarded_for, expected in (
            (None, "127.0.0.1"),
            (real, real),
            (f"8.8.8.8, {real}", real),
            (f"{real}, 10.0.1.5", real),
            (f"8.8.8.8, 10.9.9.9, {real}, 10.0.1.5", real),
            (f"junk, {real}:5123", real),
            ("8.8.8.8, 2401:4900::1, 10.0.1.5", "2401:4900::1"),
            ("10.50.1.7, 10.0.1.5", "10.50.1.7"),
        ):
            with self.subTest(forwarded_for=forwarded_for):
                extra = {"HTTP_X_FORWARDED_FOR": forwarded_for} if forwarded_for else {}
                request = RequestFactory().get("/", **extra)
                self.assertEqual(get_client_address(request), expected)

    def create_other_user(self):
        result = AppUserModel.create_user(
            name="Jane Doe",
            email="session_other@example.com",
            mobile="+919876543212",
            password=PASSWORD,
            role_ids=[self.role.id],
            require_verification=False,
            force_password_reset=False,
        )
        self.assertTrue(result["success"], result["message"])
        return result["app_user"]

    def test_used_code_of_another_user_counts_as_wrong(self):
        other = self.create_other_user()
        generate_otp("login_code", user=other)
        OTPCode.objects.filter(user=other).update(code="222222", is_used=True)
        self.request_code()
        response = self.post("login/code/confirm/", code="222222")
        self.assertContains(response, "Incorrect code", status_code=400)

    def test_expired_login_code(self):
        code = self.request_code()
        OTPCode.objects.filter(user=self.user).update(expires_at=timezone.now())
        response = self.post("login/code/confirm/", code=code)
        self.assertNotEqual(response.status_code, 200)
        self.assertContains(response, "expired", status_code=400)

    def test_users_do_not_get_the_same_code(self):
        other = self.create_other_user()
        with mock.patch(
            "zango.apps.appauth.models.secrets.randbelow", side_effect=[5, 5, 6]
        ):
            first = generate_otp("login_code", user=other)
            code = self.request_code()
        self.assertNotEqual(code, first)
        self.assertEqual(self.post("login/code/confirm/", code=code).status_code, 200)

    def test_wrong_tries_count_across_resent_codes(self):
        self.request_code()
        for _ in range(5):
            self.post("login/code/confirm/", code="1")
        code = self.request_code()
        self.assertEqual(self.post("login/code/confirm/", code="1").status_code, 403)
        self.assertEqual(self.post("login/code/confirm/", code=code).status_code, 403)
        self.assert_locked()

    def test_resent_code_works_after_five_wrong_tries(self):
        self.request_code()
        for _ in range(5):
            self.post("login/code/confirm/", code="1")
        code = self.request_code()
        self.assertEqual(self.post("login/code/confirm/", code=code).status_code, 200)

    def test_login_code_limit_per_ip(self):
        with override_settings(LOGIN_CODE_RATE_LIMIT="3/m/key"):
            statuses = [
                self.post("login/code/confirm/", code="1").status_code for _ in range(4)
            ]
        self.assertNotIn(429, statuses[:3])
        self.assertEqual(statuses[3], 429)

    def assert_sixth_request_is_refused(self, send, ok_status):
        """`send` asks for one code and returns the response."""
        for _ in range(5):
            response = send()
            self.assertEqual(response.status_code, ok_status, response.content[:300])
        codes = set(OTPCode.objects.values_list("code", flat=True))
        response = send()
        self.assertEqual(response.status_code, 429, response.content)
        self.assertIn("Too many codes", response.json()["errors"][0]["message"])
        # The last code that was sent still works
        self.assertEqual(set(OTPCode.objects.values_list("code", flat=True)), codes)

    def without_allauth_limits(self):
        # These are per minute, so six quick requests would meet them first
        return override_settings(
            ACCOUNT_RATE_LIMITS={
                "login_failed": False,
                "request_login_code": False,
                "reset_password": False,
            }
        )

    def test_login_codes_sent_per_user(self):
        with (
            self.without_allauth_limits(),
            mock.patch("zango.apps.appauth.tasks.send_email.delay") as send,
        ):
            self.assert_sixth_request_is_refused(
                lambda: self.post("login/code/request/", email=self.user.email), 401
            )
            self.assertEqual(send.call_count, 5)
        code = OTPCode.objects.get(user=self.user, otp_type="login_code").code
        self.assertEqual(self.post("login/code/confirm/", code=code).status_code, 200)

    def test_refused_requests_do_not_use_up_login_codes(self):
        def send_code():
            return self.post("login/code/request/", email=self.user.email).status_code

        with mock.patch("zango.apps.appauth.tasks.send_email.delay") as send:
            # allauth sends three per minute and refuses the rest
            self.assertEqual([send_code() for _ in range(6)], [401] * 3 + [400] * 3)
            self.assertEqual(send.call_count, 3)
            with self.without_allauth_limits():
                self.assertEqual([send_code() for _ in range(3)], [401, 401, 429])
            self.assertEqual(send.call_count, 5)

    def test_login_code_limit_is_per_user(self):
        other = self.create_other_user()
        with (
            override_settings(CODE_REQUEST_RATE_LIMIT="1/10m/key"),
            mock.patch("zango.apps.appauth.tasks.send_email.delay"),
        ):
            statuses = [
                self.post("login/code/request/", email=email).status_code
                for email in (self.user.email, self.user.email.upper(), other.email)
            ]
        self.assertEqual(statuses, [401, 429, 401])

    def test_two_factor_codes_sent_per_user(self):
        self.start_two_factor()
        with mock.patch("zango.api.app_auth.flows.v1.mfa.send_otp.delay") as send:
            self.assert_sixth_request_is_refused(
                lambda: self.client.get(AUTH + "mfa/getcode/"), 200
            )
            self.assertEqual(send.call_count, 5)

    def test_password_reset_codes_sent_per_user(self):
        self.tenant.auth_config["password_policy"]["reset"] = {
            "enabled": True,
            "by_code": True,
            "allowed_methods": ["email"],
        }
        self.tenant.save()
        with (
            self.without_allauth_limits(),
            mock.patch("zango.apps.appauth.tasks.send_email.delay") as send,
        ):
            self.assert_sixth_request_is_refused(
                lambda: self.post("password/reset/request/", email=self.user.email), 200
            )
            self.assertEqual(send.call_count, 5)

    def start_two_factor(self):
        self.user.auth_config = {"two_factor_auth": {"required": True}}
        self.user.save()
        self.assertEqual(self.password_login().status_code, 401)
        return generate_otp("two_factor_auth", user=self.user)

    def test_two_factor(self):
        code = self.start_two_factor()
        self.assertEqual(self.post("mfa/verify/", code="1").status_code, 400)
        self.assertEqual(self.post("mfa/verify/", code=code).status_code, 200)

    def test_two_factor_after_fifteen_wrong_tries(self):
        code = self.start_two_factor()
        for _ in range(15):
            self.post("mfa/verify/", code="1")
        self.assertEqual(self.post("mfa/verify/", code=code).status_code, 429)
        self.assertNotEqual(self.client.get(PROFILE).status_code, 200)

    def test_deactivated_user(self):
        self.assertEqual(self.password_login().status_code, 200)
        self.assertEqual(self.client.get(PAGE).status_code, 200)
        self.user.is_active = False
        self.user.save()
        self.assertNotEqual(self.client.get(PAGE).status_code, 200)
        # The old session does not come back with the account
        self.user.is_active = True
        self.user.save()
        self.assertNotEqual(self.client.get(PAGE).status_code, 200)
        self.user.is_active = False
        self.user.save()
        self.assertNotEqual(self.password_login().status_code, 200)
