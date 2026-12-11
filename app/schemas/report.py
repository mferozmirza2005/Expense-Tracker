from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


CurrencyCode = Annotated[
    str,
    Field(min_length=3, max_length=3, pattern=r"^[A-Z]{3}$"),
]


class MonthlyCategoryReport(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    category_id: UUID
    category_name: str
    monthly_budget: Decimal | None
    current_month_spend: Decimal
    previous_month_spend: Decimal
    budget_used_percent: Decimal | None
    change_amount: Decimal


class MonthlyReportResponse(BaseModel):
    year: int = Field(ge=2000, le=9999)
    month: int = Field(ge=1, le=12)
    base_currency: CurrencyCode

    total_spend: Decimal
    previous_month_total_spend: Decimal
    change_amount: Decimal
    change_percent: Decimal | None

    categories: list[MonthlyCategoryReport]
