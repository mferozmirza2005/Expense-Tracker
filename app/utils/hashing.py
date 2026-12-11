import hashlib
from typing import BinaryIO


CHUNK_SIZE = 1024 * 1024


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_text(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def sha256_file(
    file_obj: BinaryIO,
    chunk_size: int = CHUNK_SIZE,
) -> str:
    if chunk_size < 1:
        raise ValueError("chunk_size must be positive.")

    digest = hashlib.sha256()
    original_position = file_obj.tell()

    try:
        file_obj.seek(0)

        while chunk := file_obj.read(chunk_size):
            digest.update(chunk)

        return digest.hexdigest()
    finally:
        file_obj.seek(original_position)
