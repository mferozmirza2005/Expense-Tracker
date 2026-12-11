from collections.abc import Mapping
from typing import BinaryIO, Protocol


class ObjectStorage(Protocol):
    async def upload(
        self,
        *,
        key: str,
        file_obj: BinaryIO,
        content_type: str,
    ) -> None: ...

    async def download(self, *, key: str) -> bytes: ...

    async def download_to(
        self,
        *,
        key: str,
        destination: BinaryIO,
    ) -> int: ...

    async def delete(self, *, key: str) -> None: ...

    async def create_upload_url(
        self,
        *,
        key: str,
        content_type: str,
        expires_in: int,
    ) -> Mapping[str, object]: ...

    async def create_download_url(
        self,
        *,
        key: str,
        expires_in: int,
    ) -> str: ...
