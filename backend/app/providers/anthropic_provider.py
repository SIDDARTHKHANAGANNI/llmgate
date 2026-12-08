"""Anthropic Messages API provider, including SSE streaming."""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.config import settings
from app.providers.base import (
    BaseProvider,
    ChatRequest,
    Completion,
    ProviderError,
    StreamEvent,
    Usage,
    get_http_client,
    parse_retryable,
)


class AnthropicProvider(BaseProvider):
    name = "anthropic"
    default_model = "claude-3-5-haiku-latest"

    def __init__(self) -> None:
        self.api_key = settings.anthropic_api_key
        self.base_url = settings.anthropic_base_url.rstrip("/")

    def resolve_model(self, requested: str) -> str:
        if requested.startswith(("claude-", "anthropic.")):
            return requested
        return self.default_model

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            raise ProviderError(
                "ANTHROPIC_API_KEY is not configured",
                provider=self.name,
                retryable=False,
                kind="config_error",
            )
        return {
            "x-api-key": self.api_key,
            "anthropic-version": settings.anthropic_version,
            "Content-Type": "application/json",
        }

    def _payload(self, request: ChatRequest, stream: bool) -> dict[str, Any]:
        messages = [
            {"role": m.role, "content": m.content}
            for m in request.messages
            if m.role in {"user", "assistant"}
        ]
        payload: dict[str, Any] = {
            "model": self.resolve_model(request.model),
            "messages": messages,
            "max_tokens": request.max_tokens,
            "temperature": min(max(request.temperature, 0.0), 1.0),
            "stream": stream,
        }
        system = request.system_prompt()
        if system:
            payload["system"] = system
        if request.top_p is not None:
            payload["top_p"] = request.top_p
        if request.stop:
            payload["stop_sequences"] = request.stop
        return payload

    def _http_error(self, status_code: int, body: str) -> ProviderError:
        return ProviderError(
            f"Anthropic returned {status_code}: {body[:400]}",
            provider=self.name,
            status_code=status_code,
            retryable=parse_retryable(status_code),
            kind="http_error",
        )

    async def complete(self, request: ChatRequest) -> Completion:
        headers = self._headers()
        try:
            response = await get_http_client().post(
                f"{self.base_url}/messages",
                headers=headers,
                json=self._payload(request, stream=False),
            )
        except httpx.TimeoutException as exc:
            raise ProviderError(
                f"Anthropic timeout: {exc}", provider=self.name, retryable=True, kind="timeout"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Anthropic transport error: {exc}",
                provider=self.name,
                retryable=True,
                kind="transport",
            ) from exc

        if response.status_code >= 400:
            raise self._http_error(response.status_code, response.text)

        data = response.json()
        blocks = data.get("content") or []
        content = "".join(block.get("text", "") for block in blocks if block.get("type") == "text")
        usage = data.get("usage") or {}
        return Completion(
            content=content,
            model=data.get("model") or request.model,
            finish_reason=data.get("stop_reason") or "stop",
            usage=Usage(
                prompt_tokens=int(usage.get("input_tokens", 0)),
                completion_tokens=int(usage.get("output_tokens", 0)),
            ),
            raw=data,
        )

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        headers = self._headers()
        usage = Usage()
        finish_reason = "stop"
        try:
            async with get_http_client().stream(
                "POST",
                f"{self.base_url}/messages",
                headers=headers,
                json=self._payload(request, stream=True),
            ) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", "replace")
                    raise self._http_error(response.status_code, body)

                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data:
                        continue
                    try:
                        event = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    event_type = event.get("type")
                    if event_type == "message_start":
                        usage.prompt_tokens = int(
                            (event.get("message") or {}).get("usage", {}).get("input_tokens", 0)
                        )
                    elif event_type == "content_block_delta":
                        text = (event.get("delta") or {}).get("text")
                        if text:
                            yield StreamEvent(delta=text)
                    elif event_type == "message_delta":
                        delta_usage = event.get("usage") or {}
                        usage.completion_tokens = int(delta_usage.get("output_tokens", 0))
                        stop_reason = (event.get("delta") or {}).get("stop_reason")
                        if stop_reason:
                            finish_reason = stop_reason
                    elif event_type == "error":
                        message = (event.get("error") or {}).get("message", "unknown stream error")
                        raise ProviderError(
                            f"Anthropic stream error: {message}",
                            provider=self.name,
                            retryable=True,
                            kind="stream_error",
                        )
        except httpx.TimeoutException as exc:
            raise ProviderError(
                f"Anthropic stream timeout: {exc}",
                provider=self.name,
                retryable=True,
                kind="timeout",
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Anthropic stream transport error: {exc}",
                provider=self.name,
                retryable=True,
                kind="transport",
            ) from exc

        yield StreamEvent(done=True, finish_reason=finish_reason, usage=usage)
