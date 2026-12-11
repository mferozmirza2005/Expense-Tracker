from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.db.models.category import Category
from app.services import budget_service


def make_category(
    monthly_budget: Decimal | None = Decimal("1000.00"),
) -> Category:
    return Category(
        id=uuid4(),
        user_id=uuid4(),
        name="Food",
        monthly_budget=monthly_budget,
    )


@pytest.mark.asyncio
async def test_enqueue_event_when_spending_crosses_80_percent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enqueue_event = AsyncMock()
    monkeypatch.setattr(budget_service, "enqueue_event", enqueue_event)

    category = make_category()

    created = await budget_service.enqueue_budget_threshold_events(
        AsyncMock(),
        category=category,
        user_id=category.user_id,
        year=2026,
        month=10,
        previous_spend=Decimal("750.00"),
        current_spend=Decimal("850.00"),
        missing_rates=0,
    )

    assert created == 1
    enqueue_event.assert_awaited_once()

    payload = enqueue_event.await_args.kwargs["payload"]
    assert enqueue_event.await_args.kwargs["event_type"] == "budget_80_percent"
    assert payload["threshold_percent"] == 80
    assert payload["spending"] == "850.00"
    assert payload["threshold_amount"] == "800.00"


@pytest.mark.asyncio
async def test_enqueue_event_when_spending_crosses_100_percent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enqueue_event = AsyncMock()
    monkeypatch.setattr(budget_service, "enqueue_event", enqueue_event)

    category = make_category()

    created = await budget_service.enqueue_budget_threshold_events(
        AsyncMock(),
        category=category,
        user_id=category.user_id,
        year=2026,
        month=10,
        previous_spend=Decimal("950.00"),
        current_spend=Decimal("1000.00"),
        missing_rates=0,
    )

    assert created == 1
    enqueue_event.assert_awaited_once()

    assert (
        enqueue_event.await_args.kwargs["event_type"]
        == "budget_100_percent"
    )
    assert (
        enqueue_event.await_args.kwargs["payload"]["threshold_percent"]
        == 100
    )


@pytest.mark.asyncio
async def test_enqueue_both_events_when_spending_crosses_both_thresholds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enqueue_event = AsyncMock()
    monkeypatch.setattr(budget_service, "enqueue_event", enqueue_event)

    category = make_category()

    created = await budget_service.enqueue_budget_threshold_events(
        AsyncMock(),
        category=category,
        user_id=category.user_id,
        year=2026,
        month=10,
        previous_spend=Decimal("700.00"),
        current_spend=Decimal("1100.00"),
        missing_rates=0,
    )

    assert created == 2
    assert [
        call.kwargs["event_type"]
        for call in enqueue_event.await_args_list
    ] == [
        "budget_80_percent",
        "budget_100_percent",
    ]


@pytest.mark.asyncio
async def test_no_events_when_category_has_no_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enqueue_event = AsyncMock()
    monkeypatch.setattr(budget_service, "enqueue_event", enqueue_event)

    category = make_category(monthly_budget=None)

    created = await budget_service.enqueue_budget_threshold_events(
        AsyncMock(),
        category=category,
        user_id=category.user_id,
        year=2026,
        month=10,
        previous_spend=Decimal("0.00"),
        current_spend=Decimal("1500.00"),
        missing_rates=0,
    )

    assert created == 0
    enqueue_event.assert_not_awaited()


@pytest.mark.asyncio
async def test_no_events_when_exchange_rates_are_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enqueue_event = AsyncMock()
    monkeypatch.setattr(budget_service, "enqueue_event", enqueue_event)

    category = make_category()

    created = await budget_service.enqueue_budget_threshold_events(
        AsyncMock(),
        category=category,
        user_id=category.user_id,
        year=2026,
        month=10,
        previous_spend=Decimal("700.00"),
        current_spend=Decimal("1100.00"),
        missing_rates=1,
    )

    assert created == 0
    enqueue_event.assert_not_awaited()


@pytest.mark.asyncio
async def test_no_duplicate_event_when_spending_was_already_above_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enqueue_event = AsyncMock()
    monkeypatch.setattr(budget_service, "enqueue_event", enqueue_event)

    category = make_category()

    created = await budget_service.enqueue_budget_threshold_events(
        AsyncMock(),
        category=category,
        user_id=category.user_id,
        year=2026,
        month=10,
        previous_spend=Decimal("850.00"),
        current_spend=Decimal("900.00"),
        missing_rates=0,
    )

    assert created == 0
    enqueue_event.assert_not_awaited()


@pytest.mark.asyncio

@pytest.mark.asyncio
async def test_evaluate_category_budget_recalculates_and_enqueues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = AsyncMock()

    get_monthly_spend = AsyncMock(
        return_value=(Decimal("850.00"), 0)
    )
    enqueue_event = AsyncMock()

    monkeypatch.setattr(
        budget_service,
        "get_category_monthly_spend",
        get_monthly_spend,
    )
    monkeypatch.setattr(
        budget_service,
        "enqueue_event",
        enqueue_event,
    )

    category = make_category()

    created = await budget_service.evaluate_category_budget(
        db,
        category=category,
        user_id=category.user_id,
        year=2026,
        month=10,
        previous_spend=Decimal("750.00"),
    )

    assert created == 1

    get_monthly_spend.assert_awaited_once_with(
        db,
        user_id=category.user_id,
        category_id=category.id,
        year=2026,
        month=10,
    )

    enqueue_event.assert_awaited_once()

    assert (
        enqueue_event.await_args.kwargs["event_type"]
        == "budget_80_percent"
    )
