"""Pricing and token estimation tests."""
from __future__ import annotations

from app.pricing import (
    compute_cost,
    estimate_max_cost,
    estimate_prompt_tokens,
    estimate_tokens,
    resolve_price,
)
from app.providers.base import ChatMessage


def test_compute_cost_known_model():
    cost = compute_cost("gpt-4o", 1000, 1000)
    assert cost == 0.0125


def test_compute_cost_unknown_model_is_free():
    assert compute_cost("totally-unknown-model", 1000, 1000) == 0.0


def test_prefix_resolution_for_dated_models():
    assert resolve_price("gpt-4o-2024-11-20").input_per_1k == resolve_price("gpt-4o").input_per_1k


def test_estimate_tokens_and_budget_estimate():
    assert estimate_tokens("") == 0
    assert estimate_tokens("a" * 8) == 2
    messages = [
        ChatMessage(role="system", content="You are terse."),
        ChatMessage(role="user", content="Hello there"),
    ]
    prompt = estimate_prompt_tokens(messages)
    assert prompt > 0
    assert estimate_max_cost("gpt-4o", prompt, 100) > estimate_max_cost("gpt-4o", prompt, 10)
