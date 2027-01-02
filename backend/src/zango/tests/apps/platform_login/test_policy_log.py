from zango.apps.appauth.models import UserRoleModel
from zango.apps.dynamic_models.workspace.base import Workspace
from zango.apps.permissions.models import PolicyModel
from zango.test.cases import ZangoAppBaseTestCase


class PolicyLogTest(ZangoAppBaseTestCase):
    initialize_workspace = True

    @classmethod
    def get_test_module_path(cls):
        return "apps/platform_login"

    def test_views_open_without_login_are_logged(self):
        policy = PolicyModel.objects.create(
            name="Public",
            statement={"permissions": [{"type": "view", "name": "a.views.Open"}]},
        )
        UserRoleModel.objects.get_or_create(name="AnonymousUsers")
        UserRoleModel.objects.get_or_create(name="saml_user")
        sync = Workspace.sync_policies_with_roles
        with self.assertLogs("zango.apps.dynamic_models.workspace.base") as logs:
            sync(None, {policy.id: ["AnonymousUsers"]})
        self.assertIn("a.views.Open", logs.output[0])
        self.assertEqual(policy.role_policies.count(), 1)
        with self.assertNoLogs("zango.apps.dynamic_models.workspace.base"):
            sync(None, {policy.id: ["saml_user"]})
