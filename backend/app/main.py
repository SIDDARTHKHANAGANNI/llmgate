"""FastAPI application entrypoint."""
from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from app.config import settings
from app.db import create_all, engine
from app.gateway import BudgetExceededError, InvalidRequestError, ProviderUnavailableError
from app.logging_config import configure_logging, get_logger
from app.providers.base import close_http_client
from app.redis_client import close_redis, get_redis
from app.routers import auth, chat, dashboard, keys

logger = get_logger("llmgate.api")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging(settings.log_level)
    logger.info("starting %s", settings.app_name, extra={"environment": settings.environment})

    redis = get_redis()
    try:
        await redis.ping()
    except Exception as exc:
        logger.error("redis unavailable at startup: %s", exc)
        if settings.is_prod:
            raise

    if settings.auto_create_tables:
        await create_all()
        logger.info("database tables ensured")

    yield

    await close_http_client()
    await close_redis()
    await engine.dispose()
    logger.info("shutdown complete")


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Self-hosted OpenAI-compatible LLM gateway with observability.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "X-Request-ID",
        "X-Cache",
        "X-Provider",
        "X-Response-Time-Ms",
        "X-RateLimit-Limit",
        "X-RateLimit-Remaining",
        "X-RateLimit-Reset",
        "X-LLMGate-Cost-USD",
        "X-LLMGate-Overhead-Ms",
        "Retry-After",
    ],
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
    request.state.request_id = request_id
    started = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - started) * 1000
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Response-Time-Ms"] = f"{elapsed_ms:.3f}"
    logger.info(
        "http request",
        extra={
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            "latency_ms": round(elapsed_ms, 3),
        },
    )
    return response


@app.exception_handler(BudgetExceededError)
async def budget_handler(request: Request, exc: BudgetExceededError) -> JSONResponse:
    return JSONResponse(
        status_code=402,
        content={
            "error": {
                "message": str(exc),
                "type": "budget_exceeded",
                "code": 402,
                "spent_usd": round(exc.spent, 6),
                "cap_usd": exc.cap,
            }
        },
    )


@app.exception_handler(ProviderUnavailableError)
async def provider_handler(request: Request, exc: ProviderUnavailableError) -> JSONResponse:
    return JSONResponse(
        status_code=502,
        content={
            "error": {
                "message": str(exc),
                "type": "provider_unavailable",
                "code": 502,
            }
        },
    )


@app.exception_handler(InvalidRequestError)
async def invalid_handler(request: Request, exc: InvalidRequestError) -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={"error": {"message": str(exc), "type": "invalid_request", "code": 400}},
    )


@app.get("/", include_in_schema=False)
async def root() -> dict[str, str]:
    return {"service": settings.app_name, "docs": "/docs", "health": "/healthz"}


@app.get("/healthz", include_in_schema=False)
async def healthz() -> Response:
    redis_ok = False
    db_ok = False
    try:
        redis_ok = bool(await get_redis().ping())
    except Exception:
        redis_ok = False
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    healthy = redis_ok and db_ok
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "ok" if healthy else "degraded", "redis": redis_ok, "database": db_ok},
    )


@app.get("/metrics", include_in_schema=False)
async def metrics_endpoint() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


app.include_router(auth.router, prefix="/api")
app.include_router(keys.router, prefix="/api")
app.include_router(dashboard.router, prefix="/api")
app.include_router(chat.router)
