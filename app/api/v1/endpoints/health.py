from fastapi import APIRouter
from fastapi import HTTPException

from app.db.session import engine

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError


router = APIRouter(prefix="/health", tags=["Health"])

@router.get("/")
async def health_check():
    return {
        "status": "healthy",
        "version": "v1",
    }

@router.get("/ready")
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