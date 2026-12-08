"""Background worker: consumes the Redis log stream and batches into Postgres."""
from __future__ import annotations

import asyncio
import signal

from app.config import settings
from app.db import engine
from app.logging_config import configure_logging, get_logger
from app.logging_queue import ensure_group, process_batch
from app.redis_client import close_redis, get_redis

logger = get_logger("llmgate.worker")


async def run(stop: asyncio.Event) -> None:
    redis = get_redis()
    await ensure_group(redis)
    logger.info("worker started", extra={"stream": settings.log_stream, "group": settings.log_group})
    while not stop.is_set():
        try:
            written = await process_batch(redis)
            if written:
                logger.info("flushed request logs", extra={"count": written})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("batch failed: %s", exc)
            await asyncio.sleep(1.0)
    logger.info("worker stopping")


async def main() -> None:
    configure_logging(settings.log_level)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            signal.signal(sig, lambda *_: stop.set())

    task = asyncio.create_task(run(stop))
    await stop.wait()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    await close_redis()
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
