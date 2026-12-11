from datetime import date, datetime
from typing import Annotated
from decimal import Decimal
import uuid

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
)


CurrencyCode = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_upper=True,
        min_length=3,
        max_length=3,
        pattern=r"^[A-Z]{3}$",
    ),
]


ExpenseDescription = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=1000,
    ),
]


class ExpenseCreateRequest(BaseModel):
    category_id: uuid.UUID
    amount: Decimal = Field(
        gt=0,
        max_digits=12,
        decimal_places=2,
    )
    currency: CurrencyCode
    spent_on: date
    description: ExpenseDescription | None = None


class ExpenseUpdateRequest(BaseModel):
    category_id: uuid.UUID | None = None
    amount: Decimal | None = Field(
        default=None,
        gt=0,
        max_digits=12,
        decimal_places=2,
    )
    currency: CurrencyCode | None = None
    spent_on: date | None = None
    description: ExpenseDescription | None = None


class ExpenseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    category_id: uuid.UUID
    amount: Decimal
    currency: str
    spent_on: date
    description: str | None
    receipt_key: str | None
    version: int
    created_at: datetime
    updated_at: datetime


class ExpenseListResponse(BaseModel):
    items: list[ExpenseResponse]
    next_cursor: str | None
    has_more: bool


class ReceiptUploadRequest(BaseModel):
    content_type: str = Field(min_length=1, max_length=100)


class ReceiptUploadResponse(BaseModel):
    upload_url: str
    fields: dict[str, str]
    receipt_key: str
    expires_in: int
    max_bytes: int


class ReceiptConfirmRequest(BaseModel):
    receipt_key: str = Field(min_length=1, max_length=512)


class ReceiptDownloadResponse(BaseModel):
    download_url: str
    expires_in: int
    receipt_key: str