import json

from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qs, urlparse

from rest_framework.test import APIRequestFactory, force_authenticate

from django.contrib.auth.models import User
from django.core import signing
from django.test import RequestFactory, override_settings

from zango.api.platform.packages.v1.views import PackagesViewAPIV1
from zango.api.platform.tenancy.v1.views import AppViewAPIV1
from zango.apps.dynamic_models.permissions import (
    get_platform_user,
    is_platform_user,
    make_platform_access_token,
)
from zango.apps.shared.platformauth.models import PlatformUserModel
from zango.apps.shared.platformauth.views import (
    AppOpenIDLogin,
    OpenIDValidationView,
    get_safe_target_path,
)
from zango.apps.shared.tenancy.models import TenantModel
from zango.test.cases import ZangoAppBaseTestCase


class PlatformLoginTest(ZangoAppBaseTestCase):
    initialize_workspace = True

    @classmethod
    def get_test_module_path(cls):
        return "apps/platform_login"

    def create_platform_user(self, email, apps=(), is_superadmin=False):
        result = PlatformUserModel.create_user(
            name="Platform User",
            email=email,
            mobile="",
            password="Testpassword@123",  # pragma: allowlist secret
            is_superadmin=is_superadmin,
            require_verification=False,
        )
        self.assertTrue(result["success"], result["message"])
        user = PlatformUserModel.objects.get(email=email)
        user.apps.set(apps)
        return user

    def setUp(self):
        self.allowed = self.create_platform_user("allowed@example.com", [self.tenant])
        self.other = self.create_platform_user("other@example.com")
        self.superadmin = self.create_platform_user(
            "superadmin@example.com", is_superadmin=True
        )

    def create_app(self, user, **data):
        request = APIRequestFactory().post("/", data, format="json")
        request.tenant = self.tenant
        force_authenticate(request, user=user.user)
        with (
            mock.patch.object(
                TenantModel, "create", return_value=(self.tenant, "task-id")
            ) as create,
            mock.patch(
                "zango.api.platform.tenancy.v1.views.extract_app_details_from_zip",
                return_value=(None, "newapp", False),
            ),
        ):
            return AppViewAPIV1.as_view()(request).status_code, create.called

    def access(self, token, tenant=None):
        request = RequestFactory().get("/", {"token": token})
        request.tenant = tenant or self.tenant
        return is_platform_user(request)

    def test_access_token(self):
        token = make_platform_access_token(self.superadmin.id, self.tenant)
        self.assertTrue(self.access(token))
        # Only for the app it was made for
        self.assertFalse(self.access(token, SimpleNamespace(id=self.tenant.id + 1)))
        # Other signed values are not access tokens
        self.assertFalse(self.access(signing.dumps(self.superadmin.id)))
        token = make_platform_access_token(self.other.id, self.tenant)
        self.assertFalse(self.access(token))

    def test_package_page_token_belongs_to_the_caller(self):
        # Login users and platform users are numbered separately
        User.objects.create(username="first")
        caller = self.create_platform_user("caller@example.com", [self.tenant])
        self.assertNotEqual(caller.id, caller.user_id)
        request = APIRequestFactory().get(
            "/", {"action": "config_url", "package_name": "frame"}
        )
        request.tenant = self.tenant
        force_authenticate(request, user=caller.user)
        path = "zango.api.platform.packages.v1.views.get_package_configuration_url"
        with mock.patch(path, return_value="http://app/frame/configure/"):
            response = PackagesViewAPIV1.as_view()(
                request, app_uuid=str(self.tenant.uuid)
            )
        url = json.loads(response.content)["response"]["url"]
        token = parse_qs(urlparse(url).query)["token"][0]
        request = RequestFactory().get("/", {"token": token})
        request.tenant = self.tenant
        self.assertEqual(get_platform_user(request), caller)

    def openid_user(self, token):
        view = AppOpenIDLogin()
        view.request = RequestFactory().get("/", {"token": token})
        return view.get_user()

    @override_settings(
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    )
    def test_openid_login_token_works_once(self):
        token = OpenIDValidationView().encrypt_email(self.allowed.email)
        self.assertIsNotNone(self.openid_user(token))
        self.assertIsNone(self.openid_user(token))
        self.assertIsNone(self.openid_user(signing.dumps(self.allowed.email)))

    def test_openid_target_stays_on_our_host(self):
        self.assertEqual(
            get_safe_target_path("/auth/openid/login/"), "/auth/openid/login/"
        )
        for target in (
            ".other.com",
            "@other.com",
            "//other.com",
            "https://other.com",
            None,
        ):
            with self.subTest(target=target):
                self.assertEqual(get_safe_target_path(target), "/auth/login/")
