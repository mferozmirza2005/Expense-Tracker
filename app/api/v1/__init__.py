from fastapi import APIRouter

v1_router = APIRouter(prefix="/v1")

@v1_router.get("/health", tags=["Health"])
async def health_check():
    return {
        "status": "healthy",
        "version": "v1",
    }
