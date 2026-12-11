import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.db.models import RefreshToken, User
from app.schemas.auth import RegisterRequest, TokenResponse

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.rate_limiter import (
    register_login_attempt,
    reset_login_attempts,
)


settings = get_settings()


async def register_user(
    db: AsyncSession,
    data: RegisterRequest,
) -> User:
    email = str(data.email).strip().lower()

    existing_user = await db.scalar(
        select(User).where(User.email == email)
    )

    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        email=email,
        full_name=data.full_name.strip(),
        password_hash=hash_password(data.password),
        base_currency=data.base_currency,
    )

    db.add(user)

    try:
        await db.commit()
        await db.refresh(user)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    return user


async def authenticate_user(
    db: AsyncSession,
    redis: Redis,
    email: str,
    password: str,
) -> tuple[User, TokenResponse]:

    normalized_email = email.strip().lower()

    try:
        attempts, retry_after = await register_login_attempt(
            redis=redis,
            email=normalized_email,
            window_seconds=settings.LOGIN_RATE_WINDOW_SECONDS,
        )
    except RedisError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service temporarily unavailable.",
        ) from exc

    if attempts > settings.LOGIN_RATE_LIMIT:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    user = await db.scalar(
        select(User).where(User.email == normalized_email)
    )

    if user is None or not verify_password(
        password,
        user.password_hash,
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account is inactive.",
        )

    await reset_login_attempts(
        redis=redis,
        email=normalized_email,
    )

    raw_refresh_token = create_refresh_token()

    refresh_token_record = RefreshToken(
        user_id=user.id,
        token_hash=hash_refresh_token(raw_refresh_token),
        family_id=uuid.uuid4(),
        expires_at=datetime.now(timezone.utc)
        + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    )

    db.add(refresh_token_record)
    await db.commit()

    token_response = TokenResponse(
        access_token=create_access_token(user.id),
        refresh_token=raw_refresh_token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )

    return user, token_response


async def rotate_refresh_token(
    db: AsyncSession,
    raw_refresh_token: str,
) -> TokenResponse:
    """
    Rotate a refresh token.

    - Validate the existing token.
    - Revoke the existing token.
    - Issue a replacement in the same token family.
    - Detect reuse of previously revoked tokens.
    """

    now = datetime.now(timezone.utc)
    token_hash = hash_refresh_token(raw_refresh_token)

    # Lock the token row to prevent concurrent rotation.
    result = await db.execute(
        select(RefreshToken)
        .where(RefreshToken.token_hash == token_hash)
        .with_for_update()
    )

    stored_token = result.scalar_one_or_none()

    if stored_token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token.",
        )

    # Reuse detection:
    # A revoked token being presented again indicates possible theft.
    if stored_token.revoked_at is not None:
        await db.execute(
            select(User)
            .where(User.id == stored_token.user_id)
            .with_for_update()
        )

        await db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.user_id == stored_token.user_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )

        await db.commit()

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token reuse detected. Please log in again.",
        )

    # Reject expired refresh tokens.
    if stored_token.expires_at <= now:
        stored_token.revoked_at = now
        await db.commit()

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has expired.",
        )

    # Retrieve the associated user.
    user = await db.scalar(
        select(User).where(User.id == stored_token.user_id)
    )

    if user is None or not user.is_active:
        stored_token.revoked_at = now
        await db.commit()

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account is unavailable.",
        )

    # Revoke the old token.
    stored_token.revoked_at = now

    # Generate replacement refresh token.
    new_raw_token = create_refresh_token()

    new_token_record = RefreshToken(
        user_id=user.id,
        token_hash=hash_refresh_token(new_raw_token),
        family_id=stored_token.family_id,
        expires_at=now + timedelta(
            days=settings.REFRESH_TOKEN_EXPIRE_DAYS
        ),
    )

    db.add(new_token_record)

    # Persist revocation and replacement atomically.
    await db.commit()

    return TokenResponse(
        access_token=create_access_token(user.id),
        refresh_token=new_raw_token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


async def revoke_refresh_token(
    db: AsyncSession,
    raw_refresh_token: str,
) -> None:
    """
    Revoke a refresh token during logout.

    Unknown or already-revoked tokens are treated as
    successful logout requests.
    """

    token_hash = hash_refresh_token(raw_refresh_token)

    result = await db.execute(
        select(RefreshToken)
        .where(RefreshToken.token_hash == token_hash)
        .with_for_update()
    )

    stored_token = result.scalar_one_or_none()

    if stored_token is not None and stored_token.revoked_at is None:
        stored_token.revoked_at = datetime.now(timezone.utc)

    await db.commit()
