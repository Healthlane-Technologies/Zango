from types import SimpleNamespace
from unittest import mock

from django.db import connection
from django.test import RequestFactory

from zango.core import internal_requests
from zango.test.cases import ZangoAppBaseTestCase


class TenantRestoreTest(ZangoAppBaseTestCase):
    initialize_workspace = True

    @classmethod
    def get_test_module_path(cls):
        return "apps/platform_login"

    def test_tenant_is_restored_when_an_internal_request_fails(self):
        original = connection.tenant
        self.addCleanup(connection.set_tenant, original)
        other = SimpleNamespace(schema_name="public", domain_url=None)
        with (
            mock.patch.object(
                internal_requests,
                "import_module",
                side_effect=RuntimeError("view failed"),
            ),
            self.assertRaises(RuntimeError),
        ):
            internal_requests.process_internal_request(RequestFactory().get("/"), other)
        self.assertEqual(connection.tenant, original)
