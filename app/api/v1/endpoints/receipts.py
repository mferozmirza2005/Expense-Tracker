from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.user import User
from app.db.session import get_db
from app.dependencies import get_current_user
from app.schemas.expense import (
    ExpenseResponse,
    ReceiptConfirmRequest,
    ReceiptDownloadResponse,
    ReceiptUploadRequest,
    ReceiptUploadResponse,
)
from app.services.expense_service import (
    confirm_user_receipt,
    create_receipt_upload,
    get_receipt_download,
)


router = APIRouter(prefix="/expenses", tags=["Receipts"])


@router.post(
    "/{expense_id}/receipt/upload-url",
    response_model=ReceiptUploadResponse,
    status_code=status.HTTP_200_OK,
)
async def create_receipt_upload_url(
    expense_id: UUID,
    data: ReceiptUploadRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    return await create_receipt_upload(
        db,
        user=current_user,
        expense_id=expense_id,
        content_type=data.content_type,
    )


@router.post(
    "/{expense_id}/receipt/confirm",
    response_model=ExpenseResponse,
    status_code=status.HTTP_200_OK,
)
async def confirm_receipt(
    expense_id: UUID,
    data: ReceiptConfirmRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ExpenseResponse:
    return await confirm_user_receipt(
        db,
        user=current_user,
        expense_id=expense_id,
        receipt_key=data.receipt_key,
    )


@router.get(
    "/{expense_id}/receipt",
    response_model=ReceiptDownloadResponse,
    status_code=status.HTTP_200_OK,
)
async def get_receipt(
    expense_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    return await get_receipt_download(
        db,
        user=current_user,
        expense_id=expense_id,
    )
