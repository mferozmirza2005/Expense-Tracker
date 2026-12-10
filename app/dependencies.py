from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import (
    HTTPAuthorizationCredentials,
    HTTPBearer,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models.user import User
from app.db.session import get_db


settings = get_settings()

bearer_scheme = HTTPBearer(auto_error=False)


def unauthorized_exception() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(
        bearer_scheme
    ),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    Validate the access token and return the authenticated user.
    """

    # 1. Ensure the Authorization header contains a Bearer token.
    if credentials is None:
        raise unauthorized_exception()

    if credentials.scheme.lower() != "bearer":
        raise unauthorized_exception()

    token = credentials.credentials

    # 2. Decode and validate the JWT.
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
    except jwt.InvalidTokenError:
        raise unauthorized_exception() from None

    # 3. Ensure this is an access token, not a refresh token.
    if payload.get("type") != "access":
        raise unauthorized_exception()

    # 4. Extract and validate the user's UUID.
    subject = payload.get("sub")

    if not isinstance(subject, str):
        raise unauthorized_exception()

    try:
        user_id = UUID(subject)
    except ValueError:
        raise unauthorized_exception() from None

    # 5. Retrieve the user from PostgreSQL.
    result = await db.execute(
        select(User).where(User.id == user_id)
    )

    user = result.scalar_one_or_none()

    # 6. Reject nonexistent or inactive users.
    if user is None or not user.is_active:
        raise unauthorized_exception()

    # 7. Return the authenticated SQLAlchemy User instance.
    return user
