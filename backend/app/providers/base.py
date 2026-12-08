"""Provider abstractions and shared HTTP client."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import settings


@dataclass(slots=True)
class ChatMessage:
    role: str
    content: str


@dataclass(slots=True)
class ChatRequest:
    model: str
    messages: list[ChatMessage]
    temperature: float = 1.0
    max_tokens: int = 512
    top_p: float | None = None
    stop: list[str] | None = None
    stream: bool = False
    user: str | None = None

    def system_prompt(self) -> str:
        return "\n".join(m.content for m in self.messages if m.role == "system").strip()

    def conversation_prompt(self) -> str:
        lines = [f"{m.role}: {m.content.strip()}" for m in self.messages if m.role != "system"]
        return "\n".join(lines).strip()


@dataclass(slots=True)
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(slots=True)
class Completion:
    content: str
    model: str
    finish_reason: str
    usage: Usage
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class StreamEvent:
    delta: str = ""
    usage: Usage | None = None
    finish_reason: str | None = None
    done: bool = False
    error: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class ProviderError(Exception):
    def __init__(
        self,
        message: str,
        *,
        provider: str,
        status_code: int | None = None,
        retryable: bool = False,
        kind: str = "provider_error",
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.retryable = retryable
        self.kind = kind


class BaseProvider(ABC):
    name: str = "base"
    default_model: str = "base"

    def resolve_model(self, requested: str) -> str:
        if not requested or requested.startswith("mock"):
            return requested or self.default_model
        return requested

    @abstractmethod
    async def complete(self, request: ChatRequest) -> Completion:
        raise NotImplementedError

    @abstractmethod
    def stream(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        raise NotImplementedError


_http_client: httpx.AsyncClient | None = None


def get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None:
        _http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.provider_timeout_seconds, connect=10.0)
        )
    return _http_client


async def close_http_client() -> None:
    global _http_client
    if _http_client is not None:
        await _http_client.aclose()
        _http_client = None


def parse_retryable(status_code: int) -> bool:
    return status_code == 429 or status_code >= 500
