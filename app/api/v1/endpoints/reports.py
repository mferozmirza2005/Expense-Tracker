from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.user import User
from app.db.session import get_db
from app.dependencies import get_current_user
from app.schemas.report import MonthlyReportResponse
from app.services.report_service import get_monthly_report


router = APIRouter(prefix="/reports", tags=["Reports"])


@router.get(
    "/monthly",
    response_model=MonthlyReportResponse,
)
async def monthly_report(
    year: int = Query(ge=2000, le=9999),
    month: int = Query(ge=1, le=12),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> MonthlyReportResponse:
    return await get_monthly_report(
        db,
        user_id=current_user.id,
        year=year,
        month=month,
    )
