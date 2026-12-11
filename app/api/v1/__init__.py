from fastapi import APIRouter

from app.api.v1.endpoints import (
    auth,
    categories,
    expenses,
    expense_imports,
    health,
    notifications,
    receipts,
    reports,
    users,
)

v1_router = APIRouter(prefix="/v1")

v1_router.include_router(auth.router)
v1_router.include_router(users.router)
v1_router.include_router(categories.router)
v1_router.include_router(expenses.router)
v1_router.include_router(expense_imports.upload_router)
v1_router.include_router(expense_imports.status_router)
v1_router.include_router(receipts.router)
v1_router.include_router(reports.router)
v1_router.include_router(notifications.router)
v1_router.include_router(health.router)