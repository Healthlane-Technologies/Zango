import os

from unittest import mock

import environ

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from zango.config.settings.base import get_rate_limit


class RateLimitSettingTest(SimpleTestCase):
    def read(self, value=None, per="key"):
        values = {} if value is None else {"LIMIT": value}
        with mock.patch.dict(os.environ, values, clear=True):
            return get_rate_limit(environ.Env(LIMIT=(str, f"5/5m/{per}")), "LIMIT", per)

    def test_value_of_the_environment_is_used(self):
        self.assertEqual(self.read(), "5/5m/key")
        self.assertEqual(self.read("10/5m/key"), "10/5m/key")
        self.assertEqual(self.read("100/m/ip", per="ip"), "100/m/ip")

    def test_wrong_format_is_refused(self):
        for value in (
            "",
            "10",
            "10/5m",
            "0/m/key",
            "10/5x/key",
            "10/5m/ip",
            "ten/m/key",
        ):
            with self.subTest(value=value), self.assertRaises(ImproperlyConfigured):
                self.read(value)
