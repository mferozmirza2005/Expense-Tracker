from fastapi import APIRouter

from app.api.v1 import v1_router
from app.api.v1.endpoints import auth
from app.api.v1.endpoints import users

api_router = APIRouter(prefix="/api")

api_router.include_router(v1_router)
api_router.include_router(auth.router, prefix="/auth", tags=["Authentication"])
api_router.include_router(users.router, prefix="/users", tags=["Users"])