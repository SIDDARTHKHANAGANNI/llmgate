"""Provider registry, model routing and fallback chain construction."""
from __future__ import annotations

from app.circuit_breaker import CircuitBreaker
from app.config import settings
from app.providers.anthropic_provider import AnthropicProvider
from app.providers.base import BaseProvider
from app.providers.mock_provider import MockProvider
from app.providers.openai_provider import OpenAIProvider

_providers: dict[str, BaseProvider] = {}
_FACTORIES = {
    "openai": OpenAIProvider,
    "anthropic": AnthropicProvider,
    "mock": MockProvider,
}


def get_provider(name: str) -> BaseProvider:
    if name not in _providers:
        if name not in _FACTORIES:
            raise ValueError(f"Unknown provider: {name}")
        _providers[name] = _FACTORIES[name]()
    return _providers[name]


def register_provider(name: str, provider: BaseProvider) -> None:
    _providers[name] = provider


def reset_providers() -> None:
    _providers.clear()


def primary_provider_name(model: str) -> str:
    if model.startswith("mock"):
        return "mock"
    if model.startswith(("claude-", "anthropic.")):
        return "anthropic"
    return "openai"


def provider_chain(model: str) -> list[BaseProvider]:
    names = [primary_provider_name(model)]
    if settings.fallback_provider and settings.fallback_provider not in names:
        names.append(settings.fallback_provider)
    if settings.enable_mock_fallback and "mock" not in names:
        names.append("mock")

    chain: list[BaseProvider] = []
    for name in names:
        if name not in _FACTORIES and name not in _providers:
            continue
        chain.append(get_provider(name))
    return chain


def breakers_for_chain(chain: list[BaseProvider], redis) -> dict[str, CircuitBreaker]:
    return {provider.name: CircuitBreaker(redis, provider.name) for provider in chain}
