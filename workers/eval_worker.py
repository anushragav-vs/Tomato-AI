"""Standalone background evaluation worker processing pending EvaluationRun rows."""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from backend.database.models import EvaluationRun
from backend.database.session import dispose_engine, get_session_factory, init_db
from backend.evaluations.runner import execute_evaluation_run

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [eval-worker] %(message)s")
logger = logging.getLogger(__name__)


async def process_pending_once() -> int:
    factory = get_session_factory()
    async with factory() as session:
        pending = (
            await session.execute(select(EvaluationRun).where(EvaluationRun.status == "pending").limit(5))
        ).scalars().all()
        for run in pending:
            logger.info("Running evaluation %s (%s)", run.id, run.name)
            await execute_evaluation_run(session, run)
        return len(pending)


async def main() -> None:
    await init_db()
    logger.info("Evaluation worker started.")
    try:
        while True:
            count = await process_pending_once()
            if count == 0:
                await asyncio.sleep(2.0)
    except KeyboardInterrupt:
        logger.info("Evaluation worker shutting down.")
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
