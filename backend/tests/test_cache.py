"""Semantic cache correctness and namespace isolation."""
from __future__ import annotations

from app.cache import HashEmbedder, SemanticCache, build_namespace
from tests.helpers import chat, create_key, signup


def namespace(
    key: str = "key-a",
    model: str = "mock-small",
    temperature: float = 1.0,
    system: str = "",
) -> str:
    return build_namespace(key, model, temperature, system, "hash-ngram")


async def test_exact_prompt_roundtrip(redis_client):
    cache = SemanticCache(redis_client, HashEmbedder())
    ns = namespace()
    await cache.store("key-a", ns, "What is a token bucket?", "A rate limiter.", 10, 5)
    hit = await cache.lookup("key-a", ns, "What is a token bucket?", 0.8)
    assert hit is not None
    assert hit.response == "A rate limiter."
    assert hit.score == 1.0
    assert hit.prompt_tokens == 10


async def test_unrelated_prompt_is_not_served(redis_client):
    cache = SemanticCache(redis_client, HashEmbedder())
    ns = namespace()
    await cache.store(
        "key-a", ns, "Explain semantic caching for an LLM gateway.", "Cached answer.", 5, 5
    )
    hit = await cache.lookup(
        "key-a", ns, "Write a recipe for lemon garlic pasta.", 0.8
    )
    assert hit is None


async def test_temperature_isolated(redis_client):
    cache = SemanticCache(redis_client, HashEmbedder())
    await cache.store("key-a", namespace(temperature=1.0), "hello world", "answer", 1, 1)
    assert await cache.lookup("key-a", namespace(temperature=0.5), "hello world", 0.8) is None


async def test_model_isolated(redis_client):
    cache = SemanticCache(redis_client, HashEmbedder())
    await cache.store("key-a", namespace(model="mock-small"), "hello world", "answer", 1, 1)
    assert await cache.lookup("key-a", namespace(model="mock-large"), "hello world", 0.8) is None


async def test_system_prompt_isolated(redis_client):
    cache = SemanticCache(redis_client, HashEmbedder())
    await cache.store("key-a", namespace(system="be terse"), "hello world", "answer", 1, 1)
    assert (
        await cache.lookup("key-a", namespace(system="be verbose"), "hello world", 0.8) is None
    )


async def test_api_key_isolated(redis_client):
    cache = SemanticCache(redis_client, HashEmbedder())
    await cache.store("key-a", namespace(key="key-a"), "hello world", "answer", 1, 1)
    assert (
        await cache.lookup("key-b", namespace(key="key-b"), "hello world", 0.8) is None
    )


async def test_threshold_is_enforced(redis_client):
    cache = SemanticCache(redis_client, HashEmbedder())
    ns = namespace()
    await cache.store("key-a", ns, "hello world", "answer", 1, 1)
    # A non-identical prompt goes through the cosine path.
    assert await cache.lookup("key-a", ns, "hello there world", 1.01) is None
    assert await cache.lookup("key-a", ns, "hello there world", 0.0) is not None


async def test_entries_get_a_ttl(redis_client):
    cache = SemanticCache(redis_client, HashEmbedder())
    ns = namespace()
    await cache.store("key-a", ns, "ttl prompt", "answer", 1, 1, ttl_seconds=120)
    ttl = await redis_client.ttl(f"cache:key-a:{ns}:index")
    assert 0 < ttl <= 120


async def test_cache_opt_out_per_key(client):
    data = await signup(client)
    key = await create_key(client, data["access_token"], cache_enabled=False)
    first = await chat(client, key["key"], content="opt out prompt")
    second = await chat(client, key["key"], content="opt out prompt")
    assert first.status_code == 200
    assert first.headers["x-cache"] == "MISS"
    assert second.headers["x-cache"] == "MISS"
