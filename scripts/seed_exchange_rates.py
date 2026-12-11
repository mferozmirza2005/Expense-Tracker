"""Seed historical PKR, AED, USD and EUR exchange rates.

Source: https://open-rates.currencyfreaks.com/

The API returns foreign-currency units per USD.
The database stores USD per one unit of foreign currency.

Example:
    1 USD = 1.0 USD
    1 PKR = approximately 0.0035 USD
"""

import argparse
import asyncio
import logging
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from email.utils import parsedate_to_datetime

import httpx
from sqlalchemy.dialects.postgresql import insert

from app.db.models.exchange_rate import ExchangeRate
from app.db.session import SessionFactory


logger = logging.getLogger("exchange_rate_seeder")

API_URL = "https://open-rates.currencyfreaks.com/rates"
CURRENCIES = ("PKR", "AED", "USD", "EUR")

REQUEST_TIMEOUT = 30.0
MAX_RETRIES = 6
BASE_RETRY_DELAY = 2.0
MAX_RETRY_DELAY = 120.0
REQUEST_INTERVAL = 1.0


def retry_delay(response: httpx.Response | None, attempt: int) -> float:
    """Calculate retry delay, honoring the server's Retry-After header."""

    if response is not None:
        retry_after = response.headers.get("Retry-After")

        if retry_after:
            try:
                return min(float(retry_after), MAX_RETRY_DELAY)
            except ValueError:
                try:
                    retry_at = parsedate_to_datetime(retry_after)
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=timezone.utc)

                    seconds = (
                        retry_at - datetime.now(timezone.utc)
                    ).total_seconds()

                    return min(max(seconds, 0), MAX_RETRY_DELAY)
                except (TypeError, ValueError, OverflowError):
                    pass

    return min(
        BASE_RETRY_DELAY * (2 ** (attempt - 1)),
        MAX_RETRY_DELAY,
    )


async def fetch_rates(
    client: httpx.AsyncClient,
    target_date: date,
) -> dict[str, Decimal]:
    """Fetch and validate all required currencies for one date."""

    for attempt in range(1, MAX_RETRIES + 1):
        response = None

        try:
            response = await client.get(
                API_URL,
                params={"date": target_date.isoformat()},
            )
            response.raise_for_status()

            payload = response.json()
            rates = payload.get("rates")

            if not isinstance(rates, dict):
                raise ValueError(
                    f"Invalid API response for {target_date}: missing rates"
                )

            result: dict[str, Decimal] = {}

            for currency in CURRENCIES:
                if currency == "USD":
                    result[currency] = Decimal("1")
                    continue

                raw_rate = rates.get(currency)

                if raw_rate is None:
                    raise ValueError(
                        f"Missing {currency} rate for {target_date}"
                    )

                try:
                    units_per_usd = Decimal(str(raw_rate))
                except InvalidOperation as exc:
                    raise ValueError(
                        f"Invalid {currency} rate for {target_date}: "
                        f"{raw_rate}"
                    ) from exc

                if not units_per_usd.is_finite() or units_per_usd <= 0:
                    raise ValueError(
                        f"Non-positive {currency} rate for {target_date}"
                    )

                result[currency] = (
                    Decimal("1") / units_per_usd
                ).quantize(Decimal("0.00000001"))

            return result

        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code

            retryable = status == 429 or status >= 500

            if not retryable or attempt == MAX_RETRIES:
                raise

            delay = retry_delay(exc.response, attempt)

            logger.warning(
                "Currency API returned HTTP %s for %s. "
                "Retry %s/%s in %.1f seconds.",
                status,
                target_date,
                attempt,
                MAX_RETRIES,
                delay,
            )

            await asyncio.sleep(delay)

        except (httpx.TimeoutException, httpx.NetworkError):
            if attempt == MAX_RETRIES:
                raise

            delay = retry_delay(None, attempt)

            logger.warning(
                "Network error fetching %s. Retry %s/%s in %.1f seconds.",
                target_date,
                attempt,
                MAX_RETRIES,
                delay,
            )

            await asyncio.sleep(delay)

    raise RuntimeError(f"Unable to fetch exchange rates for {target_date}")


async def seed_exchange_rates(days: int = 90) -> int:
    """Fetch the requested period and upsert exchange rates into PostgreSQL."""

    if days < 90:
        raise ValueError("At least 90 days of exchange rates are required.")

    end_date = date.today()
    start_date = end_date - timedelta(days=days - 1)

    logger.info(
        "Fetching exchange rates from %s through %s (%s days).",
        start_date,
        end_date,
        days,
    )

    rows = []

    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT,
        headers={"User-Agent": "Ahya-Expense-Tracker/1.0"},
    ) as client:
        for offset in range(days):
            target_date = start_date + timedelta(days=offset)

            logger.info(
                "Fetching rates for %s (%s/%s).",
                target_date,
                offset + 1,
                days,
            )

            rates = await fetch_rates(client, target_date)

            for currency, rate_to_usd in rates.items():
                rows.append(
                    {
                        "currency": currency,
                        "rate_to_usd": rate_to_usd,
                        "valid_on": target_date,
                    }
                )

            # Avoid sending requests back-to-back to the provider.
            if offset < days - 1:
                await asyncio.sleep(REQUEST_INTERVAL)

    expected_rows = days * len(CURRENCIES)

    if len(rows) != expected_rows:
        raise RuntimeError(
            f"Incomplete rate dataset: expected {expected_rows} rows, "
            f"received {len(rows)}."
        )

    logger.info("Fetched %s exchange-rate rows.", len(rows))
    logger.info("Writing rates to PostgreSQL.")

    async with SessionFactory() as db:
        async with db.begin():
            statement = insert(ExchangeRate).values(rows)

            statement = statement.on_conflict_do_update(
                index_elements=[
                    ExchangeRate.currency,
                    ExchangeRate.valid_on,
                ],
                set_={
                    "rate_to_usd": statement.excluded.rate_to_usd,
                },
            )

            result = await db.execute(statement)
            affected = result.rowcount or 0

    logger.info(
        "Exchange-rate seeding completed. "
        "Rows inserted or updated: %s",
        affected,
    )

    return affected


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Seed historical PKR, AED, USD and EUR exchange rates."
        )
    )
    parser.add_argument(
        "--days",
        type=int,
        default=90,
        help="Number of calendar days to fetch (minimum 90).",
    )

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    try:
        affected = asyncio.run(seed_exchange_rates(args.days))
    except Exception:
        logger.exception("Exchange-rate seeding failed.")
        sys.exit(1)

    print(f"Exchange-rate rows inserted or updated: {affected}")


if __name__ == "__main__":
    main()
