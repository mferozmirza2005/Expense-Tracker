from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_NAME: str = "Expense Tracker"
    APP_VERSION: str = "1.0.0"
    APP_ENV: str = "development"
    DEBUG: bool = True
    LOG_LEVEL: str = "INFO"

    JWT_SECRET_KEY: str = "your_secret_key_here"
    JWT_ALGORITHM: str = "HS256"

    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    REDIS_URL: str = "redis://localhost:6379/0"

    LOGIN_RATE_LIMIT: int = 5
    LOGIN_RATE_WINDOW_SECONDS: int = 900

    DATABASE_URL: str = (
        "postgresql+asyncpg://expense_tracker_user:expense_tracker_password"
        "@localhost:5432/expense_tracker"
    )
    TEST_DATABASE_URL: str = (
        "postgresql+asyncpg://expense_tracker_user:expense_tracker_password"
        "@localhost:5432/expense_tracker_test"
    )
    TEST_REDIS_URL: str = "redis://localhost:6379/15"

    S3_ENDPOINT_URL: str = "http://localhost:9000"
    S3_ACCESS_KEY_ID: str = "minioadmin"
    S3_SECRET_ACCESS_KEY: str = "minioadmin"
    S3_BUCKET_NAME: str = "expense-tracker"
    S3_REGION: str = "us-east-1"

    IMPORT_MAX_FILE_SIZE_BYTES: int = 25 * 1024 * 1024

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
