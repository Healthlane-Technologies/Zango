from types import SimpleNamespace
from unittest import mock

from rest_framework.test import APIRequestFactory, force_authenticate

from django.core import signing
from django.db import transaction
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import URLPattern

from zango.api.platform import urls as platform_urls
from zango.api.platform.code_execution.v1.views import CodeSnippetListView
from zango.api.platform.secrets.v1.views import SecretsViewAPIV1
from zango.api.platform.tenancy.v1.views import AppViewAPIV1
from zango.apps.dynamic_models.permissions import (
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
from zango.core.permissions import IsPlatformUserAllowedApp, IsSuperAdminPlatformUser
from zango.test.cases import ZangoAppBaseTestCase


def app_scoped_views(patterns, prefix=""):
    for pattern in patterns:
        route = prefix + str(pattern.pattern)
        if isinstance(pattern, URLPattern):
            if "app_uuid" in route:
                view = pattern.callback
                yield route, getattr(view, "cls", None) or view.view_class
        else:
            yield from app_scoped_views(pattern.url_patterns, route)


class AppPanelPermissionsTest(SimpleTestCase):
    def test_every_app_url_checks_access_to_the_app(self):
        views = list(app_scoped_views(platform_urls.urlpatterns))
        self.assertGreater(len(views), 60)
        for route, view in views:
            with self.subTest(route=route, view=view.__name__):
                self.assertTrue(
                    {IsPlatformUserAllowedApp, IsSuperAdminPlatformUser}
                    & set(view.permission_classes)
                )


class PlatformUserAccessTest(ZangoAppBaseTestCase):
    initialize_workspace = True

    @classmethod
    def get_test_module_path(cls):
        return "apps/platform_access"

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

    def call(self, view, user, method="get", **kwargs):
        request = getattr(APIRequestFactory(), method)("/", {}, format="json")
        request.tenant = self.tenant
        force_authenticate(request, user=user.user)
        # A refused request rolls the transaction back, so give it its own
        with transaction.atomic():
            return view.as_view()(request, **kwargs)

    def test_only_allowed_users_reach_the_app(self):
        for view in (SecretsViewAPIV1, CodeSnippetListView):
            for user, status in (
                (self.allowed, 200),
                (self.superadmin, 200),
                (self.other, 403),
            ):
                with self.subTest(view=view.__name__, user=user.email):
                    response = self.call(view, user, app_uuid=str(self.tenant.uuid))
                    self.assertEqual(response.status_code, status)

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

    def test_creator_gets_access_to_the_new_app(self):
        for data in ({"name": "newapp"}, {"app_template": "newapp.zip"}):
            with self.subTest(data=data):
                self.other.apps.clear()
                self.assertEqual(self.create_app(self.other, **data), (200, True))
                self.assertIn(self.tenant, self.other.apps.all())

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
