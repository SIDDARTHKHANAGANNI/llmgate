"""Token estimation and USD pricing table (prices per 1K tokens)."""
from __future__ import annotations

import math
from dataclasses import dataclass

from app.providers.base import ChatMessage


@dataclass(frozen=True, slots=True)
class ModelPrice:
    input_per_1k: float
    output_per_1k: float


# Prices are illustrative list prices in USD per 1K tokens. Update as vendors change.
PRICING: dict[str, ModelPrice] = {
    "gpt-4o": ModelPrice(0.0025, 0.0100),
    "gpt-4o-mini": ModelPrice(0.00015, 0.0006),
    "gpt-4.1": ModelPrice(0.0020, 0.0080),
    "gpt-4.1-mini": ModelPrice(0.0004, 0.0016),
    "gpt-3.5-turbo": ModelPrice(0.0005, 0.0015),
    "claude-3-5-sonnet-latest": ModelPrice(0.0030, 0.0150),
    "claude-3-5-haiku-latest": ModelPrice(0.0008, 0.0040),
    "claude-3-opus-latest": ModelPrice(0.0150, 0.0750),
    "mock-small": ModelPrice(0.00005, 0.0001),
    "mock-large": ModelPrice(0.0001, 0.0002),
}

_DEFAULT_PRICE = ModelPrice(0.0, 0.0)


def resolve_price(model: str) -> ModelPrice:
    if model in PRICING:
        return PRICING[model]
    # Longest prefix wins, so dated variants map to their family price.
    matches = [name for name in PRICING if model.startswith(name)]
    if matches:
        return PRICING[max(matches, key=len)]
    return _DEFAULT_PRICE


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    # Cheap, dependency-free approximation: ~4 characters per token.
    return max(1, math.ceil(len(text) / 4))


def estimate_prompt_tokens(messages: list[ChatMessage]) -> int:
    return sum(estimate_tokens(message.content) + 4 for message in messages) + 2


def compute_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    price = resolve_price(model)
    return round(
        (prompt_tokens / 1000.0) * price.input_per_1k
        + (completion_tokens / 1000.0) * price.output_per_1k,
        8,
    )


def estimate_max_cost(model: str, prompt_tokens: int, max_tokens: int) -> float:
    price = resolve_price(model)
    return round(
        (prompt_tokens / 1000.0) * price.input_per_1k + (max_tokens / 1000.0) * price.output_per_1k,
        8,
    )


def metric_model(model: str) -> str:
    """Bound Prometheus label cardinality for arbitrary model strings."""
    if model in PRICING:
        return model
    return "other"
