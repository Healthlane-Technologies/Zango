"""
Cost computation utilities for LLM invocations.
"""

from zango.ai.providers.base import LLMUsage


def compute_anthropic_cost(usage: LLMUsage, model_info: dict) -> float:
    """
    Compute cost for Anthropic models, handling prompt caching pricing.

    Anthropic prompt caching:
    - cache_creation_tokens: 1.25x input price (2x for the part written for 1 hour)
    - cache_read_tokens: 0.1x input price, unless the model sets cache_read_cost_per_mtok
    """
    input_rate = model_info.get("input_cost_per_mtok", 0)
    output_rate = model_info.get("output_cost_per_mtok", 0)

    input_cost = (usage.input_tokens / 1_000_000) * input_rate
    output_cost = (usage.output_tokens / 1_000_000) * output_rate
    # writes cost 1.25x for the 5-minute lifetime and 2x for the 1-hour one
    long_lived = min(getattr(usage, "cache_creation_1h_tokens", 0) or 0, usage.cache_creation_tokens)
    cache_creation_cost = (
        (usage.cache_creation_tokens - long_lived) * 1.25 + long_lived * 2.0
    ) / 1_000_000 * input_rate
    # newer models publish their own cache-read price (Claude 5.5: 5% of input, not 10%)
    read_rate = model_info.get("cache_read_cost_per_mtok")
    if read_rate is None:
        read_rate = input_rate * 0.1
    cache_read_cost = (usage.cache_read_tokens / 1_000_000) * read_rate

    return round(input_cost + output_cost + cache_creation_cost + cache_read_cost, 6)
