import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import AsyncGenerator, Callable, Coroutine
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.core.redis import get_redis
from app.core.security import create_access_token, hash_password
from app.db.base import Base
import app.db.models as _models  # noqa: F401
from app.db.models.category import Category
from app.db.models.expense import Expense
from app.db.models.user import User
from app.db.session import get_db
from app.main import app


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _resolve_and_validate_test_database_url() -> str:
    """Resolve TEST_DATABASE_URL and enforce safeguards against touching non-test DBs."""
    settings = get_settings()
    test_url_raw = os.environ.get("TEST_DATABASE_URL") or settings.TEST_DATABASE_URL
    dev_url = make_url(settings.DATABASE_URL)
    test_url = make_url(test_url_raw)

    if test_url.drivername != "postgresql+asyncpg":
        raise RuntimeError(
            f"Refusing to run tests with non-asyncpg driver: {test_url.drivername!r}"
        )

    db_name = test_url.database or ""
    if not db_name:
        raise RuntimeError("TEST_DATABASE_URL must specify a database name.")

    if db_name in {"expense_tracker", "postgres", dev_url.database}:
        raise RuntimeError(
            f"Refusing to run destructive test operations against non-test database {db_name!r}."
        )

    if not db_name.endswith("_test"):
        raise RuntimeError(
            f"TEST_DATABASE_URL database name {db_name!r} must end with '_test'."
        )

    return test_url.render_as_string(hide_password=False)


def _resolve_and_validate_test_redis_url() -> str:
    """Resolve TEST_REDIS_URL and require a non-zero isolated Redis database index."""
    settings = get_settings()
    redis_url = os.environ.get("TEST_REDIS_URL") or settings.TEST_REDIS_URL
    parsed = urlparse(redis_url)
    db_path = (parsed.path or "").lstrip("/")

    if not db_path.isdigit() or int(db_path) == 0:
        raise RuntimeError(
            f"TEST_REDIS_URL must target a non-zero Redis DB index (got {redis_url!r})."
        )

    return redis_url


async def _assert_connected_to_test_database(conn: Any, expected_db_name: str) -> None:
    """Verify the live PostgreSQL connection targets the validated test database."""
    current_db = (await conn.execute(text("SELECT current_database()"))).scalar_one()
    if (
        current_db != expected_db_name
        or current_db == "expense_tracker"
        or not current_db.endswith("_test")
    ):
        raise RuntimeError(
            f"Safety abort: active database is {current_db!r}, expected {expected_db_name!r}."
        )


@pytest.fixture(scope="session")
def test_database_url() -> str:
    return _resolve_and_validate_test_database_url()


@pytest.fixture(scope="session")
def test_redis_url() -> str:
    return _resolve_and_validate_test_redis_url()


@pytest.fixture(scope="session", autouse=True)
def apply_test_migrations(test_database_url: str) -> None:
    """Apply Alembic migrations to the dedicated test database once per session."""
    env = os.environ.copy()
    env["DATABASE_URL"] = test_database_url

    alembic_bin = Path(sys.executable).with_name("alembic")
    alembic_cmd = str(alembic_bin) if alembic_bin.exists() else shutil.which("alembic")
    if not alembic_cmd:
        raise RuntimeError("Could not locate 'alembic' executable.")

    result = subprocess.run(
        [alembic_cmd, "upgrade", "head"],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "Failed to run Alembic migrations on test database.\n"
            f"STDOUT:\n{result.stdout}\n"
            f"STDERR:\n{result.stderr}"
        )


@pytest_asyncio.fixture
async def test_engine(test_database_url: str) -> AsyncGenerator[AsyncEngine, None]:
    """Create a per-test async engine with NullPool to avoid cross-loop pool reuse."""
    engine = create_async_engine(
        test_database_url,
        poolclass=NullPool,
        echo=False,
    )
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def clean_database(
    apply_test_migrations: None,
    test_engine: AsyncEngine,
    test_database_url: str,
) -> AsyncGenerator[None, None]:
    """Truncate application tables before and after each test after DB validation."""
    expected_db_name = make_url(test_database_url).database or ""
    table_names = ", ".join(
        f'"{table.name}"' for table in reversed(Base.metadata.sorted_tables)
    )

    async def _truncate() -> None:
        if not table_names:
            return
        async with test_engine.begin() as conn:
            await _assert_connected_to_test_database(conn, expected_db_name)
            await conn.execute(
                text(f"TRUNCATE TABLE {table_names} RESTART IDENTITY CASCADE")
            )

    await _truncate()
    yield
    await _truncate()


@pytest.fixture
def test_session_factory(
    test_engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    """Session factory producing independent AsyncSessions for app and concurrency tests."""
    return async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )


@pytest_asyncio.fixture
async def db_session(
    test_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncSession, None]:
    async with test_session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def test_redis(test_redis_url: str) -> AsyncGenerator[Redis, None]:
    """Provide an isolated Redis client and clean only namespaced auth rate-limit keys."""
    redis_client = Redis.from_url(
        test_redis_url,
        encoding="utf-8",
        decode_responses=True,
    )

    async def _clean_test_keys() -> None:
        keys = [key async for key in redis_client.scan_iter(match="login_failures:*")]
        if keys:
            await redis_client.delete(*keys)

    await _clean_test_keys()
    try:
        yield redis_client
    finally:
        await _clean_test_keys()
        await redis_client.aclose()


@pytest_asyncio.fixture
async def client(
    test_session_factory: async_sessionmaker[AsyncSession],
    test_redis: Redis,
) -> AsyncGenerator[AsyncClient, None]:
    """HTTPX AsyncClient wired to FastAPI via ASGITransport with test DB/Redis overrides."""

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with test_session_factory() as session:
            yield session

    async def _override_get_redis() -> Redis:
        return test_redis

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_redis] = _override_get_redis
    app.state.redis = test_redis

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as async_client:
            yield async_client
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def user_factory(
    test_session_factory: async_sessionmaker[AsyncSession],
) -> Callable[..., Coroutine[Any, Any, User]]:
    """Create and commit a User directly in the test database."""

    async def _create_user(
        *,
        email: str | None = None,
        password: str = "StrongPass123!",
        full_name: str = "Test User",
        base_currency: str = "PKR",
        is_active: bool = True,
    ) -> User:
        async with test_session_factory() as session:
            user = User(
                email=email or f"user-{uuid.uuid4().hex[:10]}@example.com",
                password_hash=hash_password(password),
                full_name=full_name,
                base_currency=base_currency,
                is_active=is_active,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)
            return user

    return _create_user


@pytest.fixture
def category_factory(
    test_session_factory: async_sessionmaker[AsyncSession],
) -> Callable[..., Coroutine[Any, Any, Category]]:
    """Create and commit a Category owned by a given user."""

    async def _create_category(
        *,
        user_id: uuid.UUID,
        name: str | None = None,
        monthly_budget: Decimal | None = Decimal("1000.00"),
    ) -> Category:
        async with test_session_factory() as session:
            category = Category(
                user_id=user_id,
                name=name or f"Category-{uuid.uuid4().hex[:8]}",
                monthly_budget=monthly_budget,
            )
            session.add(category)
            await session.commit()
            await session.refresh(category)
            return category

    return _create_category


@pytest.fixture
def expense_factory(
    test_session_factory: async_sessionmaker[AsyncSession],
) -> Callable[..., Coroutine[Any, Any, Expense]]:
    """Create and commit an Expense directly in the test database."""

    async def _create_expense(
        *,
        user_id: uuid.UUID,
        category_id: uuid.UUID,
        amount: Decimal = Decimal("50.00"),
        currency: str = "PKR",
        spent_on: date = date(2026, 10, 15),
        description: str | None = "Test expense",
    ) -> Expense:
        async with test_session_factory() as session:
            expense = Expense(
                user_id=user_id,
                category_id=category_id,
                amount=amount,
                currency=currency,
                spent_on=spent_on,
                description=description,
            )
            session.add(expense)
            await session.commit()
            await session.refresh(expense)
            return expense

    return _create_expense


@pytest.fixture
def auth_headers_for() -> Callable[[User], dict[str, str]]:
    """Build Bearer Authorization headers for a test User."""

    def _headers(user: User) -> dict[str, str]:
        token = create_access_token(user.id)
        return {"Authorization": f"Bearer {token}"}

    return _headers


@pytest_asyncio.fixture
async def test_user(
    user_factory: Callable[..., Coroutine[Any, Any, User]],
) -> User:
    return await user_factory(email="primary@example.com", full_name="Primary User")


@pytest_asyncio.fixture
async def other_user(
    user_factory: Callable[..., Coroutine[Any, Any, User]],
) -> User:
    return await user_factory(email="other@example.com", full_name="Other User")


@pytest.fixture
def auth_headers(
    test_user: User,
    auth_headers_for: Callable[[User], dict[str, str]],
) -> dict[str, str]:
    return auth_headers_for(test_user)


@pytest.fixture
def other_auth_headers(
    other_user: User,
    auth_headers_for: Callable[[User], dict[str, str]],
) -> dict[str, str]:
    return auth_headers_for(other_user)


@pytest_asyncio.fixture
async def test_category(
    category_factory: Callable[..., Coroutine[Any, Any, Category]],
    test_user: User,
) -> Category:
    return await category_factory(user_id=test_user.id, name="Groceries")


@pytest_asyncio.fixture
async def other_category(
    category_factory: Callable[..., Coroutine[Any, Any, Category]],
    other_user: User,
) -> Category:
    return await category_factory(user_id=other_user.id, name="Travel")
