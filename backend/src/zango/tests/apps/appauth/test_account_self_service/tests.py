import json

from rest_framework.test import APIRequestFactory, force_authenticate

from zango.api.app_auth.config.v1.views import AppAuthConfigViewAPIV1
from zango.api.app_auth.profile.v1.views import ProfileViewAPIV1
from zango.apps.appauth.models import AppUserModel, UserRoleModel
from zango.test.cases import ZangoAppBaseTestCase


PASSWORD = "#Testpass123"  # pragma: allowlist secret


class AccountSelfServiceTest(ZangoAppBaseTestCase):
    initialize_workspace = True

    @classmethod
    def get_test_module_path(cls):
        return "apps/appauth/test_account_self_service"

    def setUp(self):
        self.role = UserRoleModel.objects.create(name="self_service_user")
        self.admin_role = UserRoleModel.objects.create(name="self_service_admin")
        result = AppUserModel.create_user(
            name="John Doe",
            email="self_service@example.com",
            mobile="+919876543210",
            password=PASSWORD,
            role_ids=[self.role.id],
            require_verification=False,
            force_password_reset=False,
        )
        self.assertTrue(result["success"], result["message"])
        self.user = result["app_user"]

    def put(self, view, data, fmt="multipart"):
        request = APIRequestFactory().put("/", data, format=fmt)
        request.tenant = self.tenant
        force_authenticate(request, user=self.user)
        response = view.as_view()(request)
        self.user = AppUserModel.objects.get(pk=self.user.pk)
        return response

    def assert_unchanged(self):
        self.assertEqual(list(self.user.roles.all()), [self.role])
        self.assertTrue(self.user.is_active)
        self.assertEqual(self.user.email, "self_service@example.com")
        self.assertEqual(str(self.user.mobile), "+919876543210")
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_protected_fields_are_ignored(self):
        payloads = [
            {"roles": self.admin_role.id},
            {"is_active": "false"},
            {"email": "other@example.com"},
            {"mobile": "+919876543211"},
            {"password": "#Otherpass123"},  # pragma: allowlist secret
            {"app_objects": json.dumps({"1": 2})},
            {"name": "New Name", "roles": self.admin_role.id},
        ]
        for view in (ProfileViewAPIV1, AppAuthConfigViewAPIV1):
            for payload in payloads:
                for fmt in ("multipart", "json"):
                    with self.subTest(view=view.__name__, payload=payload, fmt=fmt):
                        app_objects = self.user.app_objects
                        response = self.put(view, payload, fmt)
                        self.assertEqual(response.status_code, 200)
                        self.assert_unchanged()
                        self.assertEqual(self.user.app_objects, app_objects)

    def test_name_is_saved_when_other_fields_are_ignored(self):
        payload = {"name": "New Name", "roles": self.admin_role.id}
        self.assertEqual(self.put(AppAuthConfigViewAPIV1, payload).status_code, 200)
        self.assertEqual(self.user.name, "John Doe")
        self.assertEqual(self.put(ProfileViewAPIV1, payload).status_code, 200)
        self.assertEqual(self.user.name, "New Name")
        self.assert_unchanged()

    def test_unchanged_email_and_mobile_are_accepted(self):
        response = self.put(
            ProfileViewAPIV1,
            {
                "name": "Jane Doe",
                "email": self.user.email,
                "mobile": str(self.user.mobile),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.user.name, "Jane Doe")
        self.assert_unchanged()

    def test_name_can_be_changed(self):
        response = self.put(ProfileViewAPIV1, {"name": "Jane Doe"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.user.name, "Jane Doe")
        self.assert_unchanged()

    def test_two_factor_choice_keeps_other_settings(self):
        self.user.auth_config = {"session_policy": {"max_concurrent_sessions": 1}}
        self.user.save()
        for view in (ProfileViewAPIV1, AppAuthConfigViewAPIV1):
            for required in (True, False):
                with self.subTest(view=view.__name__, required=required):
                    response = self.put(
                        view,
                        {
                            "auth_config": json.dumps(
                                {"two_factor_auth": {"required": required}}
                            )
                        },
                    )
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(
                        self.user.auth_config,
                        {
                            "session_policy": {"max_concurrent_sessions": 1},
                            "two_factor_auth": {"required": required},
                        },
                    )

    def test_other_auth_config_is_refused(self):
        before = self.user.auth_config
        for config in (
            {"session_policy": {"max_concurrent_sessions": 99}},
            {"two_factor_auth": {"required": True, "allowed_methods": ["email"]}},
            {"two_factor_auth": {"required": "false"}},
            [],
        ):
            for view in (ProfileViewAPIV1, AppAuthConfigViewAPIV1):
                with self.subTest(view=view.__name__, config=config):
                    response = self.put(view, {"auth_config": json.dumps(config)})
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(self.user.auth_config, before)

    def test_user_cannot_turn_off_two_factor_required_by_role(self):
        self.role.auth_config = {"two_factor_auth": {"required": True}}
        self.role.save()
        response = self.put(
            ProfileViewAPIV1,
            {"auth_config": json.dumps({"two_factor_auth": {"required": False}})},
        )
        self.assertEqual(response.status_code, 400)
