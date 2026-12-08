"""Provider fallback, retry and circuit-breaker behaviour."""
from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator

import pytest

from app.circuit_breaker import CircuitBreaker, CircuitState
from app.config import settings
from app.gateway import KeyContext, ProviderUnavailableError, execute_chat
from app.providers import register_provider, reset_providers
from app.providers.base import (
    BaseProvider,
    ChatMessage,
    ChatRequest,
    Completion,
    ProviderError,
    StreamEvent,
    Usage,
)


class FaultyProvider(BaseProvider):
    def __init__(
        self,
        name: str = "openai",
        failures: int = 0,
        retryable: bool = True,
        kind: str = "http_error",
    ) -> None:
        self.name = name
        self.default_model = "gpt-4o-mini"
        self.failures = failures
        self.retryable = retryable
        self.kind = kind
        self.calls = 0

    def resolve_model(self, requested: str) -> str:
        return "gpt-4o-mini"

    async def complete(self, request: ChatRequest) -> Completion:
        self.calls += 1
        if self.calls <= self.failures:
            raise ProviderError(
                "injected provider failure",
                provider=self.name,
                status_code=503 if self.retryable else 400,
                retryable=self.retryable,
                kind=self.kind,
            )
        return Completion(
            content=f"answer from {self.name}",
            model="gpt-4o-mini",
            finish_reason="stop",
            usage=Usage(prompt_tokens=12, completion_tokens=6),
        )

    def stream(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        async def generator() -> AsyncIterator[StreamEvent]:
            yield StreamEvent(done=True, finish_reason="stop", usage=Usage(1, 1))

        return generator()


def make_request() -> ChatRequest:
    return ChatRequest(
        model="gpt-4o-mini",
        messages=[ChatMessage(role="user", content="fallback test")],
        max_tokens=32,
    )


def make_context() -> KeyContext:
    return KeyContext(
        key_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        cache_enabled=False,
        monthly_budget_usd=50.0,
        request_id=f"test-{uuid.uuid4().hex[:8]}",
    )


@pytest.fixture(autouse=True)
def _fast_providers(monkeypatch):
    monkeypatch.setattr(settings, "provider_max_retries", 2)
    monkeypatch.setattr(settings, "provider_backoff_base_seconds", 0.0)
    monkeypatch.setattr(settings, "fallback_provider", "anthropic")
    monkeypatch.setattr(settings, "enable_mock_fallback", False)
    monkeypatch.setattr(settings, "circuit_failure_threshold", 2)
    yield
    reset_providers()


async def test_retries_then_succeeds(redis_client):
    provider = FaultyProvider(failures=1)
    register_provider("openai", provider)
    result = await execute_chat(make_request(), make_context(), redis_client)
    assert result.provider == "openai"
    assert provider.calls == 2


async def test_falls_back_when_primary_exhausted(redis_client):
    primary = FaultyProvider(name="openai", failures=99)
    secondary = FaultyProvider(name="anthropic", failures=0)
    register_provider("openai", primary)
    register_provider("anthropic", secondary)
    result = await execute_chat(make_request(), make_context(), redis_client)
    assert result.provider == "anthropic"
    assert result.content == "answer from anthropic"
    assert primary.calls == settings.provider_max_retries + 1


async def test_config_error_skips_to_fallback(redis_client):
    primary = FaultyProvider(name="openai", failures=99, retryable=False, kind="config_error")
    secondary = FaultyProvider(name="anthropic", failures=0)
    register_provider("openai", primary)
    register_provider("anthropic", secondary)
    result = await execute_chat(make_request(), make_context(), redis_client)
    assert result.provider == "anthropic"
    assert primary.calls == 1


async def test_non_retryable_error_does_not_fallback(redis_client):
    primary = FaultyProvider(name="openai", failures=99, retryable=False, kind="http_error")
    secondary = FaultyProvider(name="anthropic", failures=0)
    register_provider("openai", primary)
    register_provider("anthropic", secondary)
    with pytest.raises(ProviderUnavailableError):
        await execute_chat(make_request(), make_context(), redis_client)
    assert secondary.calls == 0


async def test_all_providers_down(redis_client):
    register_provider("openai", FaultyProvider(name="openai", failures=99))
    register_provider("anthropic", FaultyProvider(name="anthropic", failures=99))
    with pytest.raises(ProviderUnavailableError):
        await execute_chat(make_request(), make_context(), redis_client)


async def test_circuit_opens_and_recovers(redis_client, monkeypatch):
    monkeypatch.setattr(settings, "circuit_failure_threshold", 3)
    monkeypatch.setattr(settings, "circuit_reset_seconds", 30)
    breaker = CircuitBreaker(redis_client, "unit")
    for _ in range(3):
        await breaker.record_failure(now=100.0)
    assert await breaker.state() is CircuitState.OPEN
    assert await breaker.allow(now=105.0) is False
    assert await breaker.allow(now=131.0) is True
    assert await breaker.allow(now=131.0) is False
    await breaker.record_success()
    assert await breaker.state() is CircuitState.CLOSED


async def test_open_circuit_skips_provider(redis_client):
    primary = FaultyProvider(name="openai", failures=99)
    secondary = FaultyProvider(name="anthropic", failures=0)
    register_provider("openai", primary)
    register_provider("anthropic", secondary)
    breaker = CircuitBreaker(redis_client, "openai")
    await breaker.record_failure(now=time.time())
    await breaker.record_failure(now=time.time())
    assert await breaker.state() is CircuitState.OPEN
    result = await execute_chat(make_request(), make_context(), redis_client)
    assert result.provider == "anthropic"
    assert primary.calls == 0
