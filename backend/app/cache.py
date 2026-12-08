"""Semantic cache: MiniLM embeddings + cosine search in Redis sorted sets.

Every entry is scoped by API key, model, temperature, system prompt and embedding
backend, so a cached answer can never cross those boundaries.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import re
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import numpy as np
from redis.asyncio import Redis

from app.config import settings
from app.logging_config import get_logger

logger = get_logger(__name__)


class Embedder(Protocol):
    name: str
    dim: int

    async def embed(self, texts: Sequence[str]) -> np.ndarray: ...


class HashEmbedder:
    """Deterministic hashed n-gram embedder used for tests and offline demos."""

    name = "hash-ngram"
    dim = settings.embedding_dim

    def __init__(self, dim: int | None = None) -> None:
        self.dim = dim or settings.embedding_dim

    def _one(self, text: str) -> np.ndarray:
        vector = np.zeros(self.dim, dtype=np.float32)
        tokens = re.findall(r"[a-z0-9]+", text.lower())
        grams = tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:], strict=False)]
        for gram in grams:
            digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "big")
            index = value % self.dim
            sign = 1.0 if (value >> 63) & 1 else -1.0
            vector[index] += sign
        norm = float(np.linalg.norm(vector))
        if norm == 0.0:
            vector[0] = 1.0
            norm = 1.0
        return vector / norm

    async def embed(self, texts: Sequence[str]) -> np.ndarray:
        return np.stack([self._one(text) for text in texts]).astype(np.float32)


class SentenceTransformerEmbedder:
    name = "sentence-transformers"
    dim = settings.embedding_dim

    def __init__(self, model_name: str | None = None, dim: int | None = None) -> None:
        self.model_name = model_name or settings.embedding_model
        self.dim = dim or settings.embedding_dim
        self._model = None
        self._lock = asyncio.Lock()

    def _load(self):
        from sentence_transformers import SentenceTransformer

        return SentenceTransformer(self.model_name)

    async def embed(self, texts: Sequence[str]) -> np.ndarray:
        async with self._lock:
            if self._model is None:
                self._model = await asyncio.to_thread(self._load)
            model = self._model
        vectors = await asyncio.to_thread(
            model.encode,
            list(texts),
            normalize_embeddings=True,
            convert_to_numpy=True,
        )
        return np.asarray(vectors, dtype=np.float32)


@lru_cache
def get_embedder() -> Embedder:
    if settings.embeddings_backend == "sentence-transformers":
        if importlib.util.find_spec("sentence_transformers") is not None:
            return SentenceTransformerEmbedder()
        logger.warning(
            "sentence-transformers is not installed; using the hash embedder",
            extra={"embeddings_backend": settings.embeddings_backend},
        )
    return HashEmbedder()


def normalize_prompt(text: str) -> str:
    collapsed = re.sub(r"\s+", " ", text.strip().lower())
    return collapsed.rstrip(".!?")


def _prompt_hash(text: str) -> str:
    return hashlib.sha256(normalize_prompt(text).encode("utf-8")).hexdigest()


def build_namespace(
    key_id: str,
    model: str,
    temperature: float,
    system_prompt: str,
    embedder_name: str,
) -> str:
    material = json.dumps(
        {
            "key": key_id,
            "model": model,
            "temperature": f"{float(temperature):.4f}",
            "system": re.sub(r"\s+", " ", system_prompt.strip()),
            "embedder": embedder_name,
        },
        sort_keys=True,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]


@dataclass(slots=True)
class CacheHit:
    response: str
    prompt_tokens: int
    completion_tokens: int
    score: float


class SemanticCache:
    def __init__(self, redis: Redis, embedder: Embedder | None = None) -> None:
        self.redis = redis
        self.embedder = embedder or get_embedder()

    def _base(self, key_id: str, namespace: str) -> str:
        return f"cache:{key_id}:{namespace}"

    async def lookup(
        self,
        key_id: str,
        namespace: str,
        prompt: str,
        threshold: float,
    ) -> CacheHit | None:
        base = self._base(key_id, namespace)
        exact_id = await self.redis.get(f"{base}:exact:{_prompt_hash(prompt)}")
        if exact_id:
            entry_id = exact_id.decode() if isinstance(exact_id, bytes) else exact_id
            row = await self.redis.hgetall(f"{base}:entry:{entry_id}")
            if row:
                return self._row_to_hit(row, 1.0)

        ids = await self.redis.zrange(f"{base}:index", -settings.cache_max_entries, -1)
        if not ids:
            return None

        try:
            vector = (await self.embedder.embed([prompt]))[0]
        except Exception as exc:  # embedding failures must not fail the request
            logger.warning("cache lookup embedding failed: %s", exc)
            return None
        pipe = self.redis.pipeline()
        for entry_id in ids:
            decoded = entry_id.decode() if isinstance(entry_id, bytes) else entry_id
            pipe.hgetall(f"{base}:entry:{decoded}")
        rows = await pipe.execute()

        best: CacheHit | None = None
        best_score = -1.0
        for row in rows:
            if not row:
                continue
            raw_vector = row.get(b"vector") or row.get("vector")
            if raw_vector is None:
                continue
            candidate = np.frombuffer(raw_vector, dtype=np.float32)
            if candidate.shape != vector.shape:
                continue
            score = float(np.dot(vector, candidate))
            if score > best_score:
                best_score = score
                best = self._row_to_hit(row, score)

        if best is not None and best_score >= threshold:
            return best
        return None

    async def store(
        self,
        key_id: str,
        namespace: str,
        prompt: str,
        response: str,
        prompt_tokens: int,
        completion_tokens: int,
        ttl_seconds: int | None = None,
    ) -> None:
        ttl = ttl_seconds or settings.cache_ttl_seconds
        base = self._base(key_id, namespace)
        entry_id = uuid.uuid4().hex
        now = time.time()
        vector = (await self.embedder.embed([prompt]))[0]

        pipe = self.redis.pipeline()
        pipe.hset(
            f"{base}:entry:{entry_id}",
            mapping={
                "response": response,
                "vector": vector.astype(np.float32).tobytes(),
                "prompt_tokens": int(prompt_tokens),
                "completion_tokens": int(completion_tokens),
                "created_at": now,
            },
        )
        pipe.expire(f"{base}:entry:{entry_id}", ttl)
        pipe.zadd(f"{base}:index", {entry_id: now})
        pipe.expire(f"{base}:index", ttl)
        pipe.set(f"{base}:exact:{_prompt_hash(prompt)}", entry_id, ex=ttl)
        pipe.zremrangebyscore(f"{base}:index", 0, now - ttl)
        pipe.zremrangebyrank(f"{base}:index", 0, -(settings.cache_max_entries + 1))
        await pipe.execute()

    @staticmethod
    def _row_to_hit(row: dict, score: float) -> CacheHit:
        response = row.get(b"response") or row.get("response") or b""
        if isinstance(response, bytes):
            response = response.decode("utf-8", "replace")
        prompt_tokens = int(row.get(b"prompt_tokens") or row.get("prompt_tokens") or 0)
        completion_tokens = int(row.get(b"completion_tokens") or row.get("completion_tokens") or 0)
        return CacheHit(
            response=str(response),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            score=score,
        )
