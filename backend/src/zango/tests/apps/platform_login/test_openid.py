import json

from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.test import RequestFactory, SimpleTestCase, override_settings

from zango.apps.shared.platformauth import views
from zango.apps.shared.platformauth.utils import OpenIDValidator


class OpenIDStateTest(SimpleTestCase):
    def start(self, provider="google", **settings):
        request = RequestFactory().get(
            "/", {"redirect_url": "/auth/openid/login/"}, HTTP_HOST="testserver"
        )
        view = next(v for v in vars(views).values() if hasattr(v, "set_nonce"))
        with (
            override_settings(**settings),
            mock.patch.object(view, "set_nonce", return_value="nonce"),
        ):
            view = view()
            view.setup(request, provider=provider)
            response = view.get(request, provider=provider)
        return json.loads(response.content)["response"]["redirect_url"]

    def finish(self, state):
        request = RequestFactory().get("/", {"state": state}, HTTP_HOST="testserver")
        view = views.OpenIDValidationView()
        view.setup(request)
        valid = {"is_valid": True, "email": "john@example.com"}
        with (
            mock.patch.object(view, "get_id_token", return_value="token"),
            mock.patch.object(view, "get_validation", return_value=valid),
        ):
            return view.get(request).url

    def test_state_of_this_server_is_accepted(self):
        state = parse_qs(urlparse(self.start()).query)["state"][0]
        url = self.finish(state)
        self.assertTrue(url.startswith("https://testserver/auth/openid/login/?token="))

    def test_other_state_is_ignored(self):
        url = self.finish(json.dumps({"provider": "google", "target_url": "/other/"}))
        self.assertTrue(url.startswith("https://testserver/auth/login/"), url)

    def test_azure_tenant(self):
        azure = {"AZURE_OIDC_CLIENT_ID": "id", "AZURE_OIDC_CLIENT_SECRET": "s"}
        self.assertIn("/common/", self.start("azure", **azure))
        url = self.start("azure", AZURE_OIDC_TENANT_ID="tenant-1", **azure)
        self.assertIn("login.microsoftonline.com/tenant-1/oauth2", url)

        def decode(tenant_id):
            config = {"client_id": "id", "tenant_id": tenant_id}
            validator = OpenIDValidator(config, "token", "azure")
            path = "zango.apps.shared.platformauth.utils."
            with (
                mock.patch.object(validator, "get_public_key", return_value=""),
                mock.patch(path + "load_pem_x509_certificate"),
                mock.patch(path + "jwt.decode", return_value={"tid": "tenant-2"}),
            ):
                return validator.decode_token()

        self.assertTrue(decode(""))
        self.assertTrue(decode("tenant-2"))
        self.assertFalse(decode("tenant-1"))
