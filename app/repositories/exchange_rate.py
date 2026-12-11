from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.exchange_rate import ExchangeRate


async def get_latest_exchange_rate(
    db: AsyncSession,
    *,
    currency: str,
    on_date: date,
) -> Decimal | None:
    """Return the latest rate effective on or before the requested date."""
    statement = (
        select(ExchangeRate.rate_to_usd)
        .where(
            ExchangeRate.currency == currency,
            ExchangeRate.valid_on <= on_date,
        )
        .order_by(ExchangeRate.valid_on.desc())
        .limit(1)
    )

    result = await db.execute(statement)
    rate = result.scalar_one_or_none()

    return Decimal(str(rate)) if rate is not None else None
