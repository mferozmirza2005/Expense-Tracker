from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ImportJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    original_filename: str
    status: str
    total_rows: int
    processed_rows: int
    imported_rows: int
    failed_rows: int
    last_error: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
