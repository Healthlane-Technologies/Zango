"""
Unit tests for Bedrock live pricing: price list parsing, model matching, the
refresh task and its trigger.

The price rows below are copied from the public AWS price list files for
us-east-1 and ap-south-1 (December 2026). No network or database access.
"""

from decimal import Decimal
from unittest.mock import MagicMock, patch

import requests

from django.test import SimpleTestCase

from zango.ai import bedrock_pricing as bp
from zango.ai.tasks import _refresh_tenant_bedrock_rates
from zango.apps.ai.models.provider import AppLLMProviderModel


def _price_list(*rows):
    """Build a price list file from (attributes, unit, usd) rows."""
    products, on_demand = {}, {}
    for i, (attributes, unit, usd) in enumerate(rows):
        sku = f"SKU{i}"
        products[sku] = {"sku": sku, "attributes": attributes}
        on_demand[sku] = {
            f"{sku}.T": {
                "priceDimensions": {
                    f"{sku}.T.D": {"unit": unit, "pricePerUnit": {"USD": usd}}
                }
            }
        }
    return {"products": products, "terms": {"OnDemand": on_demand}}


def _claude(name, usagetype, usd, unit="1M tokens"):
    return (
        {
            "servicename": f"{name} (Amazon Bedrock Edition)",
            "usagetype": f"USE1-MP:USE1_{usagetype}-Units",
        },
        unit,
        usd,
    )


def _native(name, usagetype, usd, unit="1K tokens"):
    return ({"model": name, "usagetype": f"APS3-{usagetype}"}, unit, usd)


SONNET_45 = [
    # Variants first: they must not win by coming first.
    _claude("Claude Sonnet 4.5", "InputTokenCount_Batch", "1.65"),
    _claude("Claude Sonnet 4.5", "InputTokenCount_Global_Batch", "1.5"),
    _claude("Claude Sonnet 4.5", "CacheReadInputTokenCount", "0.33"),
    _claude("Claude Sonnet 4.5", "CacheWriteInputTokenCount_Global", "3.75"),
    _claude("Claude Sonnet 4.5", "Reserved_1Month_InputTPM_Geo", "0.198", "1M TPM Hour"),
    _claude("Claude Sonnet 4.5", "InputTokenCount", "3.3"),
    _claude("Claude Sonnet 4.5", "OutputTokenCount", "16.5"),
    _claude("Claude Sonnet 4.5", "InputTokenCount_Global", "3.0"),
    _claude("Claude Sonnet 4.5", "OutputTokenCount_Global", "15.0"),
]
NOVA_PRO = [
    _native("Nova Pro", "NovaPro-input-tokens-batch", "0.00047"),
    _native("Nova Pro", "NovaPro-input-tokens-flex", "0.00047"),
    _native("Nova Pro", "NovaPro-input-tokens-priority", "0.001645"),
    _native("Nova Pro", "NovaPro-input-tokens-latency-optimized", "0.001"),
    _native("Nova Pro", "NovaPro-input-tokens", "0.00094"),
    _native("Nova Pro", "NovaPro-output-tokens", "0.00376"),
]


class FindModelRatesTest(SimpleTestCase):
    def _rates(self, model_id, *rows):
        return bp.find_model_rates(model_id, bp.parse_price_list(_price_list(*rows)))

    def test_claude_priced_per_million_tokens(self):
        self.assertEqual(
            self._rates("us.anthropic.claude-sonnet-4-5-20250929-v1:0", *SONNET_45),
            {"input": Decimal("3.3"), "output": Decimal("16.5")},
        )

    def test_global_profile_uses_global_price(self):
        self.assertEqual(
            self._rates("global.anthropic.claude-sonnet-4-5-20250929-v1:0", *SONNET_45),
            {"input": Decimal("3.0"), "output": Decimal("15.0")},
        )

    def test_nova_priced_per_thousand_tokens(self):
        for model_id in ("amazon.nova-pro-v1:0", "apac.amazon.nova-pro-v1:0"):
            self.assertEqual(
                self._rates(model_id, *NOVA_PRO),
                {"input": Decimal("0.94"), "output": Decimal("3.76")},
            )

    def test_newer_claude_usagetype_format(self):
        rates = self._rates(
            "global.anthropic.claude-opus-4-8",
            _claude("Claude Opus 4.8", "input_tokens_standard", "5.5"),
            _claude("Claude Opus 4.8", "input_tokens_global_standard", "5.0"),
            _claude("Claude Opus 4.8", "output_tokens_global_standard", "25.0"),
            _claude("Claude Opus 4.8", "input_tokens_long_ctx_global_standard", "10"),
            _claude("Claude Opus 4.8", "input_tokens_global_ultrafast", "60"),
        )
        self.assertEqual(rates, {"input": Decimal("5.0"), "output": Decimal("25.0")})

    def test_other_scope_used_when_only_one_is_listed(self):
        rates = self._rates(
            "apac.anthropic.claude-sonnet-4-5-20250929-v1:0",
            _claude("Claude Sonnet 4.5", "InputTokenCount_Global", "3.0"),
        )
        self.assertEqual(rates, {"input": Decimal("3.0")})

    def test_similar_model_versions_are_not_confused(self):
        rows = [
            _claude("Claude Sonnet 4", "InputTokenCount", "3"),
            _claude("Claude 3.5 Sonnet", "InputTokenCount", "4"),
            _claude("Claude 3.5 Sonnet v2", "InputTokenCount", "5"),
        ]
        self.assertIsNone(
            self._rates("us.anthropic.claude-sonnet-4-5-20250929-v1:0", *rows)
        )
        for model_id, expected in (
            ("us.anthropic.claude-sonnet-4-20250514-v1:0", "3"),
            ("us.anthropic.claude-3-5-sonnet-20240620-v1:0", "4"),
            ("us.anthropic.claude-3-5-sonnet-20241022-v2:0", "5"),
        ):
            self.assertEqual(self._rates(model_id, *rows)["input"], Decimal(expected))

    def test_matches_by_usagetype_and_alias(self):
        rows = [
            _native("Magistral Small 1.2", "Magistral-Small-2509-input-tokens", "0.00059"),
            _native("Nova 2.0 Lite", "Nova2.0Lite-input-tokens-cross-region-global", "0.00035"),
            _native("Llama 3 70B", "Llama3-70B-input-tokens", "0.00318"),
            _native("gpt-oss-120b", "gpt-oss-120b-input-tokens", "0.00018"),
        ]
        for model_id, expected in (
            ("mistral.magistral-small-2509", "0.59"),
            ("global.amazon.nova-2-lite-v1:0", "0.35"),
            ("meta.llama3-70b-instruct-v1:0", "3.18"),
            ("openai.gpt-oss-120b-1:0", "0.18"),
        ):
            self.assertEqual(self._rates(model_id, *rows)["input"], Decimal(expected))


class ParsePriceListTest(SimpleTestCase):
    def test_unknown_unit_and_zero_price_are_skipped(self):
        parsed = bp.parse_price_list(
            _price_list(
                _native("Nova Pro", "NovaPro-input-tokens", "0.94", "hour"),
                _native("Nova Pro", "NovaPro-output-tokens", "0.0000000000"),
            )
        )
        self.assertEqual(parsed, {})

    def test_conflicting_prices_are_dropped(self):
        parsed = bp.parse_price_list(
            _price_list(
                _claude("Claude 2.0", "InputTokenCount", "22.04"),
                _claude("Claude 2.0", "InputTokenCount", "8.0"),
                _claude("Claude 2.0", "OutputTokenCount", "24.0"),
            )
        )
        self.assertEqual(
            parsed, {"claude20": {"regional": {"output": Decimal("24.0")}}}
        )

    def test_empty_file(self):
        self.assertEqual(bp.parse_price_list({}), {})


class FetchRegionRatesTest(SimpleTestCase):
    @patch("zango.ai.bedrock_pricing.requests.get")
    def test_merges_both_services(self, mock_get):
        files = {
            "/AmazonBedrockFoundationModels/": _price_list(*SONNET_45),
            "/AmazonBedrock/": _price_list(*NOVA_PRO),
        }

        def _get(url, timeout):
            self.assertIn("/ap-south-1/", url)
            body = next(v for k, v in files.items() if k in url)
            return MagicMock(json=MagicMock(return_value=body))

        mock_get.side_effect = _get
        rates = bp.fetch_region_rates("ap-south-1")
        self.assertEqual(set(rates), {"claudesonnet45", "novapro"})

    @patch("zango.ai.bedrock_pricing.requests.get")
    def test_network_failure_returns_no_rates(self, mock_get):
        mock_get.side_effect = requests.ConnectionError("no egress")
        self.assertEqual(bp.fetch_region_rates("us-east-1"), {})


class RefreshTenantRatesTest(SimpleTestCase):
    NOVA = "apac.amazon.nova-pro-v1:0"

    def _refresh(self, *rows, rates=None):
        for row in rows:
            row.save = MagicMock()
        provider = MagicMock()
        provider._decrypt_config.return_value = {"aws_region": "ap-south-1"}
        provider.enabled_models.all.return_value = rows
        if rates is None:
            rates = bp.parse_price_list(_price_list(*NOVA_PRO))
        with patch(
            "zango.apps.ai.models.provider.AppLLMProvider.objects"
        ) as objects, patch(
            "zango.ai.bedrock_pricing.fetch_region_rates", return_value=rates
        ) as fetch:
            objects.filter.return_value = [provider, provider]
            updated = _refresh_tenant_bedrock_rates({})
        self.assertEqual(fetch.call_count, 1)  # cached across providers
        return updated

    def test_updates_existing_row_and_is_repeatable(self):
        row = AppLLMProviderModel(model_id=self.NOVA)
        # Two providers share the row here, so it is refreshed twice.
        self.assertEqual(self._refresh(row), 2)
        self.assertEqual(row.input_cost_per_mtok_override, Decimal("0.94"))
        self.assertEqual(row.output_cost_per_mtok_override, Decimal("3.76"))
        self.assertEqual(row.pricing_source, "aws_live")
        self.assertIsNotNone(row.rates_updated_at)

    def test_manual_rates_are_kept(self):
        for source in ("manual", None):
            row = AppLLMProviderModel(
                model_id=self.NOVA,
                input_cost_per_mtok_override=Decimal("0.5"),
                pricing_source=source,
            )
            self.assertEqual(self._refresh(row), 0)
            self.assertEqual(row.input_cost_per_mtok_override, Decimal("0.5"))
            row.save.assert_not_called()

    def test_existing_rates_kept_when_price_list_unavailable(self):
        row = AppLLMProviderModel(
            model_id=self.NOVA,
            input_cost_per_mtok_override=Decimal("0.94"),
            pricing_source="aws_live",
        )
        self.assertEqual(self._refresh(row, rates={}), 0)
        self.assertEqual(row.input_cost_per_mtok_override, Decimal("0.94"))


class TriggerRefreshTest(SimpleTestCase):
    @patch("zango.ai.tasks.refresh_bedrock_pricing.delay")
    @patch("zango.api.platform.ai.v1.views.connection")
    @patch("zango.api.platform.ai.v1.views.transaction")
    def test_enqueued_only_after_commit(self, transaction, connection, delay):
        from zango.api.platform.ai.v1.views import _trigger_bedrock_pricing_refresh

        connection.schema_name = "tenant1"
        _trigger_bedrock_pricing_refresh(MagicMock(id=7, provider_slug="bedrock"))
        delay.assert_not_called()

        transaction.on_commit.call_args.args[0]()
        delay.assert_called_once_with(provider_id=7, schema_name="tenant1")

    @patch("zango.api.platform.ai.v1.views.transaction")
    def test_other_providers_ignored(self, transaction):
        from zango.api.platform.ai.v1.views import _trigger_bedrock_pricing_refresh

        _trigger_bedrock_pricing_refresh(MagicMock(provider_slug="openai"))
        transaction.on_commit.assert_not_called()
