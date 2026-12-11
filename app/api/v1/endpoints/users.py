from fastapi import APIRouter, Depends

from app.dependencies import get_current_user
from app.db.models.user import User


router = APIRouter(prefix="/users", tags=["Users"])


@router.get("/me")
async def get_me(
    current_user: User = Depends(get_current_user),
) -> dict[str, str | bool | None]:
    return {
        "id": str(current_user.id),
        "email": current_user.email,
        "full_name": current_user.full_name,
        "is_active": current_user.is_active,
    }
