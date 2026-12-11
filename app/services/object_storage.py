import inspect
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from typing import Any, BinaryIO

import aioboto3
from botocore.exceptions import ClientError

from app.config import get_settings
from app.core.constants import RECEIPT_URL_EXPIRE_SECONDS, RECEIPT_MAX_BYTES


settings = get_settings()
session = aioboto3.Session()

DOWNLOAD_CHUNK_SIZE = 1024 * 1024


@asynccontextmanager
async def get_s3_client() -> AsyncIterator:
    async with session.client(
        "s3",
        endpoint_url=settings.S3_ENDPOINT_URL,
        aws_access_key_id=settings.S3_ACCESS_KEY_ID,
        aws_secret_access_key=settings.S3_SECRET_ACCESS_KEY,
        region_name=settings.S3_REGION,
    ) as client:
        yield client


async def ensure_bucket_exists() -> None:
    async with get_s3_client() as client:
        try:
            await client.head_bucket(Bucket=settings.S3_BUCKET_NAME)
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code")

            if error_code not in {"404", "NoSuchBucket", "NotFound"}:
                raise

            await client.create_bucket(
                Bucket=settings.S3_BUCKET_NAME,
            )


async def upload_file(
    *,
    key: str,
    file_obj: BinaryIO,
    content_type: str = "application/octet-stream",
) -> None:
    async with get_s3_client() as client:
        await client.upload_fileobj(
            file_obj,
            settings.S3_BUCKET_NAME,
            key,
            ExtraArgs={"ContentType": content_type},
        )


async def download_file(*, key: str) -> bytes:
    """Retained for existing callers; avoid this for large imports."""
    async with get_s3_client() as client:
        response = await client.get_object(
            Bucket=settings.S3_BUCKET_NAME,
            Key=key,
        )

        async with response["Body"] as stream:
            return await stream.read()


async def download_file_to(
    *,
    key: str,
    destination: BinaryIO,
    chunk_size: int = DOWNLOAD_CHUNK_SIZE,
) -> int:
    """
    Download an S3 object incrementally into a seekable binary file.

    Returns the number of downloaded bytes.
    """
    if chunk_size < 1:
        raise ValueError("chunk_size must be positive.")

    total_bytes = 0

    async with get_s3_client() as client:
        response = await client.get_object(
            Bucket=settings.S3_BUCKET_NAME,
            Key=key,
        )

        async with response["Body"] as stream:
            while True:
                chunk = await stream.read(chunk_size)

                if not chunk:
                    break

                destination.write(chunk)
                total_bytes += len(chunk)

    destination.flush()
    destination.seek(0)

    return total_bytes


async def delete_file(*, key: str) -> None:
    async with get_s3_client() as client:
        await client.delete_object(
            Bucket=settings.S3_BUCKET_NAME,
            Key=key,
        )


def detect_receipt_type(header: bytes) -> str | None:
    """Identify a receipt from its leading bytes. Executables are rejected."""
    if header.startswith(b"MZ") or header.startswith(b"\x7fELF"):
        return None
    if header.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if header.startswith(b"%PDF"):
        return "pdf"
    return None


async def _resolve(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def create_presigned_upload(
    *,
    key: str,
    content_type: str,
    expires_in: int = RECEIPT_URL_EXPIRE_SECONDS,
) -> dict[str, Any]:
    async with get_s3_client() as client:
        result = await _resolve(
            client.generate_presigned_post(
                Bucket=settings.S3_BUCKET_NAME,
                Key=key,
                Fields={"Content-Type": content_type},
                Conditions=[
                    {"bucket": settings.S3_BUCKET_NAME},
                    {"key": key},
                    {"Content-Type": content_type},
                    ["content-length-range", 1, RECEIPT_MAX_BYTES],
                ],
                ExpiresIn=expires_in,
            )
        )

    return {
        "upload_url": result["url"],
        "fields": {str(name): str(item) for name, item in result["fields"].items()},
    }


async def create_presigned_download(
    *,
    key: str,
    expires_in: int = RECEIPT_URL_EXPIRE_SECONDS,
) -> str:
    async with get_s3_client() as client:
        url = await _resolve(
            client.generate_presigned_url(
                "get_object",
                Params={
                    "Bucket": settings.S3_BUCKET_NAME,
                    "Key": key,
                },
                ExpiresIn=expires_in,
            )
        )
    return str(url)


async def head_object(*, key: str) -> dict[str, int] | None:
    async with get_s3_client() as client:
        try:
            response = await client.head_object(
                Bucket=settings.S3_BUCKET_NAME,
                Key=key,
            )
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            if error_code in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise

    return {"content_length": int(response.get("ContentLength") or 0)}


async def read_object_prefix(*, key: str, length: int = 32) -> bytes:
    if length < 1:
        raise ValueError("length must be positive.")

    async with get_s3_client() as client:
        response = await client.get_object(
            Bucket=settings.S3_BUCKET_NAME,
            Key=key,
            Range=f"bytes=0-{length - 1}",
        )
        async with response["Body"] as stream:
            return await stream.read(length)