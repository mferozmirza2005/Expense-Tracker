from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi import HTTPException

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import engine

from redis.asyncio import Redis

from app.api.router import api_router
from app.config import get_settings
from app.core.error_handlers import (
    app_exception_handler,
    http_exception_handler,
    validation_exception_handler,
)
from app.core.exceptions import AppException
from app.core.loggings import setup_logging

settings = get_settings()

setup_logging(settings.LOG_LEVEL)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    redis_client = Redis.from_url( # pyright: ignore[reportUnknownMemberType]
        settings.REDIS_URL,
        encoding="utf-8",
        decode_responses=True,
    )

    app.state.redis = redis_client

    try:
        await redis_client.ping() # pyright: ignore[reportUnknownMemberType]
        yield

    finally:
        await redis_client.aclose()
        await engine.dispose()


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    debug=settings.DEBUG,
    lifespan=lifespan,
)

app.add_exception_handler(
    AppException,
    app_exception_handler,
)

app.add_exception_handler(
    StarletteHTTPException,
    http_exception_handler,
)

app.add_exception_handler(
    RequestValidationError,
    validation_exception_handler,
)

app.include_router(api_router)

@app.get("/health/ready", tags=["Health"])
async def readiness_check():
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

        return {"status": "ready", "database": "connected"}

    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail="Database unavailable.",
        ) from exc