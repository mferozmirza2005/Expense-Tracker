from collections.abc import Callable, Coroutine
from typing import Any

from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.user import User


async def test_database_is_isolated_and_migrated(db_session: AsyncSession) -> None:
    current_db = (await db_session.execute(text("SELECT current_database()"))).scalar_one()
    assert current_db == "expense_tracker_test"

    alembic_rev = (
        await db_session.execute(text("SELECT version_num FROM alembic_version"))
    ).scalar_one()
    assert alembic_rev == "e042009b6045"


async def test_client_and_dependency_overrides_use_test_db(
    client: AsyncClient,
    test_user: User,
    auth_headers: dict[str, str],
) -> None:
    response = await client.get("/api/v1/users/me", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["id"] == str(test_user.id)
    assert response.json()["email"] == test_user.email


async def test_database_isolation_seed_row(
    user_factory: Callable[..., Coroutine[Any, Any, User]],
    db_session: AsyncSession,
) -> None:
    await user_factory(email="isolated-check@example.com")
    count = len((await db_session.scalars(select(User))).all())
    assert count == 1


async def test_database_isolation_starts_clean(db_session: AsyncSession) -> None:
    users = (await db_session.scalars(select(User))).all()
    assert users == []
