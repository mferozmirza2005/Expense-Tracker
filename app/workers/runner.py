import asyncio
import logging

from app.workers.cleanup_worker import process_cleanup_batch
from app.workers.csv_worker import process_import_batch
from app.workers.outbox_worker import process_outbox_batch


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 5
OUTBOX_BATCH_SIZE = 50
IMPORT_BATCH_SIZE = 1


async def run_worker() -> None:
    logger.info("Background worker started")

    while True:
        has_work = False

        try:
            result = await process_outbox_batch(
                batch_size=OUTBOX_BATCH_SIZE,
            )

            if result["claimed"]:
                has_work = True
                logger.info("Outbox batch result: %s", result)

        except asyncio.CancelledError:
            logger.info("Background worker shutting down")
            raise

        except Exception:
            logger.exception("Outbox worker iteration failed")

        try:
            result = await process_import_batch(
                batch_size=IMPORT_BATCH_SIZE,
            )

            if result["claimed"]:
                has_work = True
                logger.info("Import batch result: %s", result)

        except asyncio.CancelledError:
            logger.info("Background worker shutting down")
            raise

        except Exception:
            logger.exception("Import worker iteration failed")

        try:
            result = await process_cleanup_batch()

            if result["claimed"]:
                has_work = True
                logger.info("Receipt cleanup result: %s", result)

        except asyncio.CancelledError:
            logger.info("Background worker shutting down")
            raise

        except Exception:
            logger.exception("Receipt cleanup iteration failed")

        if not has_work:
            await asyncio.sleep(POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        logger.info("Background worker stopped")