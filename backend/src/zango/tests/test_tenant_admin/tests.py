from django.test import override_settings

from zango.test.cases import ZangoAppBaseTestCase
from zango.test.client import ZangoClient


class TenantAdminTest(ZangoAppBaseTestCase):
    def setUp(self):
        # FastTenantTestCase ignores override_settings on the class.
        overrides = override_settings(ROOT_URLCONF="zango.tests.test_tenant_admin.urls")
        overrides.enable()
        self.addCleanup(overrides.disable)
        self.client = ZangoClient(self.tenant)

    def test_admin_is_hidden(self):
        for path in ("/admin/", "/admin/login/", "/admin/unknown/"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)
        res = self.client.post("/admin/login/", {"username": "a", "password": "b"})
        self.assertEqual(res.status_code, 404)

    def test_app_is_served(self):
        self.assertEqual(self.client.get("/api/v1/appauth/config/").status_code, 200)

    def test_admin_can_be_enabled(self):
        with self.settings(TENANT_ADMIN_ENABLED=True):
            self.assertEqual(self.client.get("/admin/login/").status_code, 200)
