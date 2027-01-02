import copy
import json
import tempfile

from unittest import mock

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings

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
                    self.put_form(PROFILE, **{field: value}).status_code, 400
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
        self.assertEqual(self.put_config(app_objects={"1": 999}).status_code, 400)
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

    def test_login_code_limit_per_ip(self):
        with override_settings(LOGIN_CODE_RATE_LIMIT="3/m/ip"):
            statuses = [
                self.post("login/code/confirm/", code="1").status_code for _ in range(4)
            ]
        self.assertNotIn(429, statuses[:3])
        self.assertEqual(statuses[3], 429)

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
