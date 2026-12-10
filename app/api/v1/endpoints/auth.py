from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession
from redis.asyncio import Redis

from app.db.session import get_db
from app.core.redis import get_redis
from app.schemas.auth import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
    RefreshRequest,
    MessageResponse
)
from app.services.auth_service import (
    authenticate_user,
    register_user,
    rotate_refresh_token,
    revoke_refresh_token,
)


router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(
    data: RegisterRequest,
    db: AsyncSession = Depends(get_db),
):
    return await register_user(db, data)


@router.post(
    "/login",
    response_model=TokenResponse,
)
async def login(
    data: LoginRequest,
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    _, tokens = await authenticate_user(
        db=db,
        redis=redis,
        email=str(data.email),
        password=data.password,
    )

    return tokens


@router.post(
    "/refresh",
    response_model=TokenResponse,
)
async def refresh(
    data: RefreshRequest,
    db: AsyncSession = Depends(get_db),
):
    return await rotate_refresh_token(
        db,
        data.refresh_token,
    )


@router.post(
    "/logout",
    response_model=MessageResponse,
)
async def logout(
    data: RefreshRequest,
    db: AsyncSession = Depends(get_db),
):
    await revoke_refresh_token(
        db,
        data.refresh_token,
    )

    return {
        "message": "Successfully logged out."
    }