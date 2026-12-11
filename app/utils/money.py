from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


MONEY_QUANTUM = Decimal("0.01")
RATE_QUANTUM = Decimal("0.00000001")


def to_decimal(value: Decimal | int | float | str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Invalid monetary value.") from exc

    if not result.is_finite():
        raise ValueError("Monetary value must be finite.")

    return result


def quantize_money(
    value: Decimal | int | float | str,
) -> Decimal:
    return to_decimal(value).quantize(
        MONEY_QUANTUM,
        rounding=ROUND_HALF_UP,
    )


def convert_currency(
    amount: Decimal | int | float | str,
    source_rate_to_usd: Decimal | int | float | str,
    target_rate_to_usd: Decimal | int | float | str,
) -> Decimal:
    """Convert using USD value per one unit of each currency."""
    amount_value = to_decimal(amount)
    source_rate = to_decimal(source_rate_to_usd)
    target_rate = to_decimal(target_rate_to_usd)

    if source_rate <= 0 or target_rate <= 0:
        raise ValueError("Exchange rates must be positive.")

    usd_value = amount_value * source_rate
    target_value = usd_value / target_rate

    return quantize_money(target_value)
