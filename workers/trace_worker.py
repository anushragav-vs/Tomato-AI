"""Standalone asynchronous trace worker consuming events from Redis Streams."""

from __future__ import annotations

import asyncio
import logging
import os

from backend.database.session import dispose_engine, init_db
from backend.redis_client import redis_client
from backend.tracing.pipeline import flush_traces_once

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [trace-worker] %(message)s")
logger = logging.getLogger(__name__)


async def main() -> None:
    await init_db()
    await redis_client.connect()
    consumer = os.getenv("HOSTNAME", "trace-worker-1")
    logger.info("Trace worker started (consumer=%s, mode=%s)", consumer, redis_client.mode)
    try:
        while True:
            saved = await flush_traces_once(consumer_name=consumer)
            if saved:
                logger.info("Flushed %d trace events to database.", saved)
            else:
                await asyncio.sleep(0.25)
    except KeyboardInterrupt:
        logger.info("Trace worker shutting down.")
    finally:
        await redis_client.close()
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
