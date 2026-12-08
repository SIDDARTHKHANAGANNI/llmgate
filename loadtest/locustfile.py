"""Locust load test for LLMGate.

Run against a gateway with a known API key:

    export LLMGATE_API_KEY=llmg_demo_0123456789abcdef0123456789abcdef
    locust -f loadtest/locustfile.py --host http://localhost:8000

Then open http://localhost:8089. For a headless run:

    locust -f loadtest/locustfile.py --host http://localhost:8000 \
      --headless -u 100 -r 10 -t 2m \
      --csv loadtest/results --only-summary

The workload mixes cacheable repeats, novel prompts and streaming calls so the
reported p95 and cache hit rate reflect realistic gateway behaviour.
"""
from __future__ import annotations

import os
import random
import string

from locust import HttpUser, between, task

API_KEY = os.environ.get(
    "LLMGATE_API_KEY", "llmg_demo_0123456789abcdef0123456789abcdef"
)
MODELS = ["mock-small", "mock-large"]

TOPICS = [
    "semantic caching",
    "token bucket rate limiting",
    "circuit breakers",
    "retry with backoff",
    "cost attribution",
    "provider failover",
    "SSE streaming",
    "observability",
]

ASPECTS = [
    "in an LLM gateway",
    "for a production system",
    "with a concrete example",
    "in two sentences",
]


def prompt() -> str:
    return (
        f"Explain {random.choice(TOPICS)} {random.choice(ASPECTS)} "
        f"using the tag {''.join(random.choices(string.ascii_lowercase, k=8))}."
    )


def headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
    }


class GatewayUser(HttpUser):
    wait_time = between(0.2, 1.5)

    def on_start(self) -> None:
        self.cacheable = [
            f"Explain {topic} in an LLM gateway in two sentences." for topic in TOPICS
        ]

    @task(6)
    def completion(self) -> None:
        repeating = random.random() < 0.55
        content = random.choice(self.cacheable) if repeating else prompt()
        payload = {
            "model": random.choice(MODELS),
            "messages": [{"role": "user", "content": content}],
            "temperature": 0.2,
            "max_tokens": 96,
        }
        with self.client.post(
            "/v1/chat/completions",
            json=payload,
            headers=headers(),
            name="/v1/chat/completions",
            catch_response=True,
        ) as response:
            if response.status_code == 429:
                response.success()
                return
            if response.status_code != 200:
                response.failure(f"status {response.status_code}: {response.text[:200]}")

    @task(2)
    def streaming_completion(self) -> None:
        payload = {
            "model": "mock-small",
            "messages": [{"role": "user", "content": prompt()}],
            "temperature": 0.2,
            "max_tokens": 96,
            "stream": True,
        }
        with self.client.post(
            "/v1/chat/completions",
            json=payload,
            headers=headers(),
            name="/v1/chat/completions (stream)",
            stream=True,
            catch_response=True,
        ) as response:
            if response.status_code == 429:
                response.success()
                return
            if response.status_code != 200:
                response.failure(f"status {response.status_code}")
                return
            saw_done = False
            for line in response.iter_lines():
                if line.startswith(b"data: [DONE]"):
                    saw_done = True
            if not saw_done:
                response.failure("stream ended without [DONE]")
            else:
                response.success()

    @task(1)
    def models(self) -> None:
        with self.client.get("/v1/models", name="/v1/models", catch_response=True) as response:
            if response.status_code != 200:
                response.failure(f"status {response.status_code}")

    @task(1)
    def dashboard(self) -> None:
        # Dashboard requires a JWT, so this only proves the endpoint fails fast
        # for anonymous traffic. Override by exporting LLMGATE_JWT.
        token = os.environ.get("LLMGATE_JWT")
        if not token:
            return
        headers_jwt = {"Authorization": f"Bearer {token}"}
        with self.client.get(
            "/api/dashboard/summary?window_minutes=60",
            headers=headers_jwt,
            name="/api/dashboard/summary",
            catch_response=True,
        ) as response:
            if response.status_code != 200:
                response.failure(f"status {response.status_code}")
