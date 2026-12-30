from unittest import mock

from django.core import signing
from django.test import SimpleTestCase

from zango.api.app_auth.flows.v1.saml import SALT, read_token, sign_token


class SAMLTokenTest(SimpleTestCase):
    def test_valid_token(self):
        self.assertEqual(read_token(sign_token({"a": 1}, "id"), "id"), {"a": 1})

    def test_request_id_is_not_the_key(self):
        payload = {"request_id": "id", "data": {"a": 1}}
        for token in (
            signing.dumps({"a": 1}, key="id"),
            signing.dumps(payload, key="id", salt=SALT),
        ):
            with self.assertRaises(signing.BadSignature):
                read_token(token, "id")

    def test_token_of_another_request(self):
        with self.assertRaises(signing.BadSignature):
            read_token(sign_token({"a": 1}, "other"), "id")

    def test_expired_token(self):
        with mock.patch("django.core.signing.time.time", return_value=1000):
            token = sign_token({"a": 1}, "id")
        with mock.patch("django.core.signing.time.time", return_value=1301):
            with self.assertRaises(signing.SignatureExpired):
                read_token(token, "id")
