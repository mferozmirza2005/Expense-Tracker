import base64
import binascii
import hashlib
import hmac
import json
from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from app.config import get_settings


CURSOR_VERSION = 1
CURSOR_TTL = timedelta(hours=24)
MAX_CURSOR_LENGTH = 2048


def _cursor_secret() -> bytes:
    settings = get_settings()
    return settings.JWT_SECRET_KEY.encode("utf-8")


def _invalid_cursor():
    from app.core.exceptions import AppException
    from fastapi import status

    return AppException(
        message="The pagination cursor is invalid or has expired.",
        code="INVALID_CURSOR",
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
    )


def build_filter_hash(filters: dict[str, Any]) -> str:
    normalized = {
        key: str(value) if value is not None else None
        for key, value in sorted(filters.items())
    }

    serialized = json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")

    return hashlib.sha256(serialized).hexdigest()


def encode_cursor(
    *,
    spent_on: date,
    expense_id: UUID,
    snapshot_created_at: datetime,
    filter_hash: str,
) -> str:
    if snapshot_created_at.tzinfo is None:
        raise ValueError("Snapshot timestamp must be timezone-aware.")

    now = datetime.now(timezone.utc)

    payload = {
        "v": CURSOR_VERSION,
        "spent_on": spent_on.isoformat(),
        "id": str(expense_id),
        "snapshot": snapshot_created_at.isoformat(),
        "filters": filter_hash,
        "exp": int((now + CURSOR_TTL).timestamp()),
    }

    encoded_payload = base64.urlsafe_b64encode(
        json.dumps(
            payload,
            separators=(",", ":"),
        ).encode("utf-8")
    ).rstrip(b"=")

    signature = hmac.new(
        _cursor_secret(),
        encoded_payload,
        hashlib.sha256,
    ).digest()

    encoded_signature = base64.urlsafe_b64encode(
        signature
    ).rstrip(b"=")

    return (
        encoded_payload.decode("ascii")
        + "."
        + encoded_signature.decode("ascii")
    )


def decode_cursor(
    token: str,
    *,
    expected_filter_hash: str,
) -> dict[str, Any]:
    if not isinstance(token, str) or not token:
        raise _invalid_cursor()

    if len(token) > MAX_CURSOR_LENGTH:
        raise _invalid_cursor()

    try:
        encoded_payload, encoded_signature = token.split(".")

        payload_part = encoded_payload.encode("ascii")
        signature_part = encoded_signature.encode("ascii")

        signature = base64.b64decode(
            signature_part + b"=" * (-len(signature_part) % 4),
            altchars=b"-_",
            validate=True,
        )

        if len(signature) != hashlib.sha256().digest_size:
            raise _invalid_cursor()

        expected_signature = hmac.new(
            _cursor_secret(),
            payload_part,
            hashlib.sha256,
        ).digest()

        if not hmac.compare_digest(signature, expected_signature):
            raise _invalid_cursor()

        payload_bytes = base64.b64decode(
            payload_part + b"=" * (-len(payload_part) % 4),
            altchars=b"-_",
            validate=True,
        )

        payload = json.loads(payload_bytes)

        if not isinstance(payload, dict):
            raise _invalid_cursor()

        expected_keys = {
            "v",
            "spent_on",
            "id",
            "snapshot",
            "filters",
            "exp",
        }

        if set(payload.keys()) != expected_keys:
            raise _invalid_cursor()

        if type(payload["v"]) is not int:
            raise _invalid_cursor()

        if payload["v"] != CURSOR_VERSION:
            raise _invalid_cursor()

        if not all(
            isinstance(payload[key], str)
            for key in ("spent_on", "id", "snapshot", "filters")
        ):
            raise _invalid_cursor()

        if type(payload["exp"]) is not int:
            raise _invalid_cursor()

        if payload["exp"] <= int(datetime.now(timezone.utc).timestamp()):
            raise _invalid_cursor()

        if not hmac.compare_digest(
            payload["filters"],
            expected_filter_hash,
        ):
            raise _invalid_cursor()

        spent_on = date.fromisoformat(payload["spent_on"])
        expense_id = UUID(payload["id"])
        snapshot = datetime.fromisoformat(payload["snapshot"])

        if snapshot.tzinfo is None or snapshot.utcoffset() is None:
            raise _invalid_cursor()

        return {
            "spent_on": spent_on,
            "id": expense_id,
            "snapshot_created_at": snapshot,
        }

    except Exception as exc:
        from app.core.exceptions import AppException

        if isinstance(exc, AppException):
            raise

        if isinstance(
            exc,
            (
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                UnicodeError,
                binascii.Error,
                OverflowError,
            ),
        ):
            raise _invalid_cursor() from exc

        raise
