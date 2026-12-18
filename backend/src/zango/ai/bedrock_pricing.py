"""
AWS Bedrock on-demand token pricing from the public AWS price list files.

Used **only by the off-request refresh task**
(``zango.ai.tasks.refresh_bedrock_pricing``), never on the LLM request path.

AWS publishes the Price List as static JSON, one file per service and region,
with no authentication. That is the same data ``pricing:GetProducts`` returns,
without needing AWS credentials or IAM permissions.

Things about that data which the parsing below depends on:

- Bedrock pricing spans two services. ``AmazonBedrockFoundationModels`` has the
  marketplace models (current Claude, Cohere...), ``AmazonBedrock`` the rest
  (Nova, Llama, Mistral...).
- Rows name models for humans ("Claude Sonnet 4.5", "Nova Pro") and carry no
  Bedrock model ID, so names are normalised before comparing.
- Units vary per row ("1K tokens", "1M tokens").
- One model has many rows: batch, flex, priority, cache, reserved, long-context,
  latency-optimised... Only the standard on-demand rows apply to our calls, so
  those are allow-listed and everything else is ignored.
- "Global" cross-region inference can be cheaper than regional inference.

Failures degrade to "no rates": the caller writes nothing and models keep the
rates they already have.
"""

import re

from decimal import Decimal, InvalidOperation

import requests

from loguru import logger


PRICE_LIST_URL = (
    "https://pricing.us-east-1.amazonaws.com"
    "/offers/v1.0/aws/{service}/current/{region}/index.json"
)
# When both services list a model, the first one wins.
PRICE_LIST_SERVICES = ("AmazonBedrockFoundationModels", "AmazonBedrock")
REQUEST_TIMEOUT_SECONDS = 60

GEOGRAPHY_PREFIXES = ("us.", "eu.", "apac.", "global.")

REGIONAL = "regional"
GLOBAL = "global"

# Multiplier from the listed unit to a price per million tokens.
_UNIT_TO_MTOK = {"1k tokens": 1000, "1m tokens": 1}

# Standard on-demand usage types. Patterns are anchored at the end so variants
# ("-batch", "_Global_Batch", "-flex", "_long_ctx_standard"...) do not match.
_USAGETYPE_PATTERNS = (
    # USE1-MP:USE1_InputTokenCount-Units, ..._OutputTokenCount_Global-Units
    re.compile(
        r"^[A-Z0-9]+-MP:[A-Z0-9]+_(?P<direction>input|output)TokenCount"
        r"(?P<global>_Global)?-Units$",
        re.IGNORECASE,
    ),
    # USE1-MP:USE1_input_tokens_standard-Units, ..._output_tokens_global_standard-Units
    re.compile(
        r"^[A-Z0-9]+-MP:[A-Z0-9]+_(?P<direction>input|output)_tokens"
        r"(?P<global>_global)?_standard-Units$",
        re.IGNORECASE,
    ),
    # USE1-NovaPro-input-tokens, USE1-Nova2.0Lite-output-tokens-cross-region-global
    re.compile(
        r"^[A-Z0-9]+-(?P<stem>.+?)-(?P<direction>input|output)-tokens"
        r"(?P<global>-cross-region-global)?$",
        re.IGNORECASE,
    ),
)
# Same shape as the standard rows, but not text tokens on the Converse endpoint.
_IGNORED_STEM = re.compile(r"mantle|speech|audio|image|video|latency", re.IGNORECASE)

# Model IDs whose AWS display name cannot be derived from the ID.
# Keys are model IDs without geography prefix; values are AWS names.
_NAME_ALIASES = {
    "amazon.nova-2-lite-v1:0": "Nova 2.0 Lite",
    "amazon.nova-2-pro-v1:0": "Nova 2.0 Pro",
    "deepseek.v3-v1:0": "DeepSeek V3.1",
    "mistral.mistral-large-2402-v1:0": "Mistral Large",
    "mistral.voxtral-small-24b-2507": "Voxtral Small 1.0",
    "nvidia.nemotron-nano-12b-v2": "NVIDIA Nemotron Nano 2 VL",
}


def strip_geography_prefix(model_id: str) -> str:
    """``apac.amazon.nova-pro-v1:0`` → ``amazon.nova-pro-v1:0``."""
    for prefix in GEOGRAPHY_PREFIXES:
        if model_id.startswith(prefix):
            return model_id[len(prefix) :]
    return model_id


def _normalize(text: str) -> str:
    """Reduce a name to comparable characters, dropping tuning suffixes."""
    text = re.sub(r"\(amazon bedrock edition\)", "", text.lower())
    text = re.sub(r"[-\s](instruct|it)\b", "", text)
    return re.sub(r"[^a-z0-9]", "", text)


def _model_id_names(model_id: str) -> list[str]:
    """Normalised names a model ID may be listed under, most specific first."""
    bare = strip_geography_prefix(model_id)
    if bare in _NAME_ALIASES:
        return [_normalize(_NAME_ALIASES[bare])]

    vendor, _, stem = bare.partition(".")
    # Drop the revision: "-v1:0", "-v0:2", "-1:0", "-v1". Keep v2 and above,
    # which AWS treats as a distinct model ("Claude 3.5 Sonnet v2").
    stem = re.sub(r":\d+$", "", stem)
    stem = re.sub(r"-(v[01]|1)$", "", stem)
    # Drop the release date: "-20250929".
    stem = re.sub(r"-20\d{6}(?=-|$)", "", stem)
    return [_normalize(stem), _normalize(f"{vendor}.{stem}")]


def _parse_usagetype(usagetype: str):
    """Return ``(direction, scope, stem)`` for a standard on-demand row, or None."""
    for pattern in _USAGETYPE_PATTERNS:
        match = pattern.match(usagetype)
        if not match:
            continue
        groups = match.groupdict()
        stem = groups.get("stem") or ""
        if _IGNORED_STEM.search(stem):
            return None
        scope = GLOBAL if groups["global"] else REGIONAL
        return groups["direction"].lower(), scope, stem
    return None


def _price_per_mtok(dimension: dict):
    """Price per million tokens as a Decimal, or None if it cannot be derived."""
    multiplier = _UNIT_TO_MTOK.get((dimension.get("unit") or "").lower())
    if multiplier is None:
        return None
    try:
        price = Decimal((dimension.get("pricePerUnit") or {})["USD"])
    except (KeyError, TypeError, InvalidOperation):
        return None
    # AWS lists some not-really-free rows at 0; never treat those as a rate.
    return price * multiplier if price > 0 else None


def parse_price_list(price_list: dict) -> dict:
    """Parse one price list file.

    Returns ``{name: {scope: {"input": Decimal, "output": Decimal}}}`` where
    ``name`` is normalised and ``scope`` is ``"regional"`` or ``"global"``. If a
    name has conflicting prices for the same direction, that price is dropped
    rather than guessed.
    """
    on_demand = (price_list.get("terms") or {}).get("OnDemand") or {}
    found: dict = {}

    for sku, product in (price_list.get("products") or {}).items():
        attributes = product.get("attributes") or {}
        parsed = _parse_usagetype(attributes.get("usagetype") or "")
        if parsed is None:
            continue
        direction, scope, stem = parsed

        display_name = attributes.get("model") or attributes.get("servicename") or ""
        names = {_normalize(display_name), _normalize(stem)} - {""}

        for term in (on_demand.get(sku) or {}).values():
            for dimension in (term.get("priceDimensions") or {}).values():
                price = _price_per_mtok(dimension)
                if price is None:
                    continue
                for name in names:
                    found.setdefault((name, scope, direction), set()).add(price)

    rates: dict = {}
    for (name, scope, direction), prices in found.items():
        if len(prices) == 1:
            rates.setdefault(name, {}).setdefault(scope, {})[direction] = prices.pop()
    return rates


def fetch_region_rates(region: str) -> dict:
    """Fetch and parse the rates for one region. Returns ``{}`` if unavailable."""
    rates: dict = {}
    for service in PRICE_LIST_SERVICES:
        url = PRICE_LIST_URL.format(service=service, region=region)
        try:
            response = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
            response.raise_for_status()
            parsed = parse_price_list(response.json())
        except (requests.RequestException, ValueError) as e:
            logger.warning(
                f"[bedrock_pricing] could not fetch {service} for {region}: {e}"
            )
            continue
        for name, scopes in parsed.items():
            rates.setdefault(name, scopes)
    return rates


def find_model_rates(model_id: str, region_rates: dict):
    """Return ``{"input": Decimal, "output": Decimal}`` for a model ID, or None.

    Either key may be absent. ``global.`` IDs use global prices and all others
    regional prices. If AWS lists only the other scope, that is used: it is a
    close approximation, whereas no rate at all would record the call as free.
    """
    is_global = model_id.startswith("global.")
    preferred, other = (GLOBAL, REGIONAL) if is_global else (REGIONAL, GLOBAL)
    for name in _model_id_names(model_id):
        scopes = region_rates.get(name)
        if scopes:
            return scopes.get(preferred) or scopes.get(other)
    return None
