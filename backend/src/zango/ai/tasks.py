"""
Celery tasks for async LLM completions.
"""

from celery import shared_task
from loguru import logger


@shared_task(bind=True, name="zango.ai.async_llm_complete")
def async_llm_complete(
    self,
    provider_name,
    messages,
    model,
    tools=None,
    temperature=1.0,
    max_tokens=4096,
    system=None,
    triggered_by="celery",
    **kwargs,
):
    """
    Execute an LLM completion asynchronously via Celery.
    Messages and tools should already be serialized as dicts.
    """
    from zango.ai import get_provider
    from zango.ai.providers.base import LLMMessage, LLMToolDef

    try:
        client = get_provider(provider_name)

        # Reconstruct LLMMessage objects from serialized dicts
        llm_messages = [
            LLMMessage(role=m["role"], content=m["content"]) for m in messages
        ]

        llm_tools = None
        if tools:
            llm_tools = [
                LLMToolDef(
                    name=t["name"],
                    description=t["description"],
                    input_schema=t["input_schema"],
                )
                for t in tools
            ]

        response = client.complete(
            messages=llm_messages,
            model=model,
            tools=llm_tools,
            temperature=temperature,
            max_tokens=max_tokens,
            system=system,
            triggered_by=triggered_by,
            **kwargs,
        )

        return {
            "content": response.content,
            "stop_reason": response.stop_reason,
            "input_tokens": response.usage.input_tokens,
            "output_tokens": response.usage.output_tokens,
            "cost_usd": response.cost_usd,
            "model": response.model,
            "latency_ms": response.latency_ms,
        }

    except Exception as e:
        logger.error(f"Async LLM completion failed: {e}")
        raise


@shared_task(name="zango.ai.update_tool_usage_stats")
def update_tool_usage_stats():
    """
    Periodic task — run daily at 2 AM.
    Aggregates AppLLMToolCall records to update usage stats on AppLLMTool.
    avg_execution_ms is computed over the last 24 hours of successful calls.
    Runs across all active tenants.
    """
    from datetime import timedelta

    from django_tenants.utils import schema_context

    from django.db.models import Avg, Count, Max, Q
    from django.utils import timezone

    from zango.apps.shared.tenancy.models import TenantModel

    cutoff_24h = timezone.now() - timedelta(hours=24)

    for tenant in TenantModel.objects.exclude(schema_name="public"):
        try:
            with schema_context(tenant.schema_name):
                from zango.apps.ai.models.tool import AppLLMTool, AppLLMToolCall

                for tool_record in AppLLMTool.objects.filter(is_active=True):
                    calls = AppLLMToolCall.objects.filter(tool=tool_record)

                    stats = calls.aggregate(
                        total=Count("id"),
                        errors=Count("id", filter=Q(status="error")),
                        timeouts=Count("id", filter=Q(status="timeout")),
                        last_called=Max("created_at"),
                    )

                    avg_ms = calls.filter(
                        status="success", created_at__gte=cutoff_24h
                    ).aggregate(avg=Avg("execution_time_ms"))["avg"]

                    tool_record.total_calls = stats["total"] or 0
                    tool_record.total_errors = stats["errors"] or 0
                    tool_record.total_timeouts = stats["timeouts"] or 0
                    tool_record.avg_execution_ms = int(avg_ms) if avg_ms else 0
                    tool_record.last_called_at = stats["last_called"]
                    tool_record.save(
                        update_fields=[
                            "total_calls",
                            "total_errors",
                            "total_timeouts",
                            "avg_execution_ms",
                            "last_called_at",
                        ]
                    )
        except Exception as e:
            logger.error(
                f"Error updating tool usage stats for tenant {tenant.schema_name}: {e}"
            )
            raise


@shared_task(name="zango.ai.refresh_bedrock_pricing")
def refresh_bedrock_pricing(provider_id=None, schema_name=None):
    """Refresh AWS Bedrock cost rates from the public AWS price list.

    Runs off the request path (daily beat + on provider create/validate). Each
    region's price list is fetched at most once per run, and only for regions
    that a provider uses. Rates are written to the existing
    ``AppLLMProviderModel`` rows; no rows are created.

    Admin-set rates are never overwritten. If the price list is unavailable,
    existing rates are left as they are.

    Args:
        provider_id: Refresh only this provider. IDs are per tenant, so pass
            ``schema_name`` with it.
        schema_name: Refresh only this tenant.
    """
    from django_tenants.utils import schema_context

    from zango.apps.shared.tenancy.models import TenantModel

    tenants = TenantModel.objects.exclude(schema_name="public")
    if schema_name is not None:
        tenants = tenants.filter(schema_name=schema_name)

    rates_by_region = {}
    updated = 0
    for tenant in tenants:
        try:
            with schema_context(tenant.schema_name):
                updated += _refresh_tenant_bedrock_rates(rates_by_region, provider_id)
        except Exception as e:
            # Keep going: one bad tenant should not abort the whole refresh.
            logger.error(
                f"[refresh_bedrock_pricing] tenant {tenant.schema_name} failed: {e}"
            )

    logger.info(f"[refresh_bedrock_pricing] updated {updated} model rate row(s).")
    return updated


def _refresh_tenant_bedrock_rates(rates_by_region, provider_id=None):
    """Write live rates onto the current tenant's Bedrock model rows.

    ``rates_by_region`` is a cache shared across tenants, filled on demand.
    Returns the number of rows updated.
    """
    from django.utils import timezone

    from zango.ai.bedrock_pricing import fetch_region_rates, find_model_rates
    from zango.apps.ai.models.provider import AppLLMProvider

    providers = AppLLMProvider.objects.filter(provider_slug="bedrock", is_enabled=True)
    if provider_id is not None:
        providers = providers.filter(id=provider_id)

    updated = 0
    for provider in providers:
        region = provider._decrypt_config().get("aws_region") or "us-east-1"
        if region not in rates_by_region:
            rates_by_region[region] = fetch_region_rates(region)
        region_rates = rates_by_region[region]
        if not region_rates:
            continue

        unpriced = []
        for row in provider.enabled_models.all():
            if row.has_manual_rates:
                continue
            rates = find_model_rates(row.model_id, region_rates)
            if not rates:
                unpriced.append(row.model_id)
                continue

            # A missing direction is cleared, not kept: cost calculation then
            # falls back to the provider's static rate for that direction.
            row.input_cost_per_mtok_override = rates.get("input")
            row.output_cost_per_mtok_override = rates.get("output")
            row.pricing_source = row.PRICING_SOURCE_AWS_LIVE
            row.rates_updated_at = timezone.now()
            row.save(
                update_fields=[
                    "input_cost_per_mtok_override",
                    "output_cost_per_mtok_override",
                    "pricing_source",
                    "rates_updated_at",
                ]
            )
            updated += 1

        if unpriced:
            logger.info(
                f"[refresh_bedrock_pricing] no {region} price for: "
                f"{', '.join(sorted(unpriced))}"
            )

    return updated
