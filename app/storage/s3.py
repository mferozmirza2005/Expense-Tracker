from collections.abc import Mapping
from typing import BinaryIO

from app.services import object_storage


class S3ObjectStorage:
    """S3-compatible adapter backed by the existing object storage service."""

    async def upload(
        self,
        *,
        key: str,
        file_obj: BinaryIO,
        content_type: str = "application/octet-stream",
    ) -> None:
        await object_storage.upload_file(
            key=key,
            file_obj=file_obj,
            content_type=content_type,
        )

    async def download(self, *, key: str) -> bytes:
        return await object_storage.download_file(key=key)

    async def download_to(
        self,
        *,
        key: str,
        destination: BinaryIO,
    ) -> int:
        return await object_storage.download_file_to(
            key=key,
            destination=destination,
        )

    async def delete(self, *, key: str) -> None:
        await object_storage.delete_file(key=key)

    async def create_upload_url(
        self,
        *,
        key: str,
        content_type: str,
        expires_in: int = 900,
    ) -> Mapping[str, object]:
        return await object_storage.create_presigned_upload(
            key=key,
            content_type=content_type,
            expires_in=expires_in,
        )

    async def create_download_url(
        self,
        *,
        key: str,
        expires_in: int = 900,
    ) -> str:
        return await object_storage.create_presigned_download(
            key=key,
            expires_in=expires_in,
        )
