"""OpenAI chat-completions provider, including SSE streaming."""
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


class OpenAIProvider(BaseProvider):
    name = "openai"
    default_model = "gpt-4o-mini"

    def __init__(self) -> None:
        self.api_key = settings.openai_api_key
        self.base_url = settings.openai_base_url.rstrip("/")

    def resolve_model(self, requested: str) -> str:
        if requested.startswith(("gpt-", "o1", "o3", "o4", "chatgpt-")):
            return requested
        return self.default_model

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            raise ProviderError(
                "OPENAI_API_KEY is not configured",
                provider=self.name,
                retryable=False,
                kind="config_error",
            )
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def _payload(self, request: ChatRequest, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.resolve_model(request.model),
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "stream": stream,
        }
        if stream:
            payload["stream_options"] = {"include_usage": True}
        if request.top_p is not None:
            payload["top_p"] = request.top_p
        if request.stop:
            payload["stop"] = request.stop
        if request.user:
            payload["user"] = request.user
        return payload

    def _http_error(self, status_code: int, body: str) -> ProviderError:
        return ProviderError(
            f"OpenAI returned {status_code}: {body[:400]}",
            provider=self.name,
            status_code=status_code,
            retryable=parse_retryable(status_code),
            kind="http_error",
        )

    async def complete(self, request: ChatRequest) -> Completion:
        headers = self._headers()
        try:
            response = await get_http_client().post(
                f"{self.base_url}/chat/completions",
                headers=headers,
                json=self._payload(request, stream=False),
            )
        except httpx.TimeoutException as exc:
            raise ProviderError(
                f"OpenAI timeout: {exc}", provider=self.name, retryable=True, kind="timeout"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"OpenAI transport error: {exc}", provider=self.name, retryable=True, kind="transport"
            ) from exc

        if response.status_code >= 400:
            raise self._http_error(response.status_code, response.text)

        data = response.json()
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        usage = data.get("usage") or {}
        return Completion(
            content=message.get("content") or "",
            model=data.get("model") or request.model,
            finish_reason=choice.get("finish_reason") or "stop",
            usage=Usage(
                prompt_tokens=int(usage.get("prompt_tokens", 0)),
                completion_tokens=int(usage.get("completion_tokens", 0)),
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
                f"{self.base_url}/chat/completions",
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
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    raw_usage = chunk.get("usage")
                    if raw_usage:
                        usage = Usage(
                            prompt_tokens=int(raw_usage.get("prompt_tokens", 0)),
                            completion_tokens=int(raw_usage.get("completion_tokens", 0)),
                        )
                    for choice in chunk.get("choices") or []:
                        delta = (choice.get("delta") or {}).get("content")
                        if delta:
                            yield StreamEvent(delta=delta)
                        if choice.get("finish_reason"):
                            finish_reason = choice["finish_reason"]
        except httpx.TimeoutException as exc:
            raise ProviderError(
                f"OpenAI stream timeout: {exc}", provider=self.name, retryable=True, kind="timeout"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"OpenAI stream transport error: {exc}",
                provider=self.name,
                retryable=True,
                kind="transport",
            ) from exc

        yield StreamEvent(done=True, finish_reason=finish_reason, usage=usage)
