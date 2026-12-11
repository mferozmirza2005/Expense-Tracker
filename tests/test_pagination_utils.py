import base64
import hashlib
import hmac
import json
from datetime import date, datetime, timezone
from uuid import uuid4

import pytest

from app.core.exceptions import AppException
from app.utils.pagination import (
    CURSOR_TTL,
    _cursor_secret,
    build_filter_hash,
    decode_cursor,
    encode_cursor,
)


def _valid_cursor() -> tuple[str, str]:
    filters = {"currency": "USD", "category_id": None}
    filter_hash = build_filter_hash(filters)

    token = encode_cursor(
        spent_on=date(2026, 10, 15),
        expense_id=uuid4(),
        snapshot_created_at=datetime.now(timezone.utc),
        filter_hash=filter_hash,
    )

    return token, filter_hash


def _sign_payload(payload: dict) -> str:
    encoded = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode()
    ).rstrip(b"=")

    signature = hmac.new(
        _cursor_secret(),
        encoded,
        hashlib.sha256,
    ).digest()

    encoded_signature = base64.urlsafe_b64encode(
        signature
    ).rstrip(b"=")

    return (
        encoded.decode("ascii")
        + "."
        + encoded_signature.decode("ascii")
    )


def test_cursor_round_trip():
    token, filter_hash = _valid_cursor()

    decoded = decode_cursor(
        token,
        expected_filter_hash=filter_hash,
    )

    assert decoded["spent_on"] == date(2026, 10, 15)
    assert decoded["id"]
    assert decoded["snapshot_created_at"].tzinfo is not None


def test_cursor_rejects_tampering():
    token, filter_hash = _valid_cursor()

    payload_part, signature_part = token.split(".")
    tampered = payload_part[:-1] + (
        "A" if payload_part[-1] != "A" else "B"
    )

    with pytest.raises(AppException) as exc_info:
        decode_cursor(
            tampered + "." + signature_part,
            expected_filter_hash=filter_hash,
        )

    assert exc_info.value.code == "INVALID_CURSOR"


def test_cursor_rejects_filter_mismatch():
    token, _ = _valid_cursor()

    with pytest.raises(AppException) as exc_info:
        decode_cursor(
            token,
            expected_filter_hash=build_filter_hash(
                {"currency": "EUR"}
            ),
        )

    assert exc_info.value.code == "INVALID_CURSOR"


@pytest.mark.parametrize(
    "token",
    [
        "",
        "invalid-token",
        "a.b.c",
        "!!!!.!!!!",
        "a" * 2049,
    ],
)
def test_cursor_rejects_malformed_tokens(token):
    with pytest.raises(AppException) as exc_info:
        decode_cursor(
            token,
            expected_filter_hash=build_filter_hash({}),
        )

    assert exc_info.value.code == "INVALID_CURSOR"


def test_cursor_rejects_expired_token():
    token, filter_hash = _valid_cursor()
    payload_part, _ = token.split(".")

    payload = json.loads(
        base64.urlsafe_b64decode(
            payload_part + "=" * (-len(payload_part) % 4)
        )
    )

    payload["exp"] = int(
        (datetime.now(timezone.utc) - CURSOR_TTL).timestamp()
    ) - 1

    expired_token = _sign_payload(payload)

    with pytest.raises(AppException) as exc_info:
        decode_cursor(
            expired_token,
            expected_filter_hash=filter_hash,
        )

    assert exc_info.value.code == "INVALID_CURSOR"


@pytest.mark.parametrize(
    "field,value",
    [
        ("v", True),
        ("exp", True),
        ("id", 123),
        ("snapshot", None),
        ("spent_on", []),
        ("extra", "unexpected"),
    ],
)
def test_cursor_rejects_invalid_payload_structure(field, value):
    token, filter_hash = _valid_cursor()
    payload_part, _ = token.split(".")

    payload = json.loads(
        base64.urlsafe_b64decode(
            payload_part + "=" * (-len(payload_part) % 4)
        )
    )

    payload[field] = value
    malformed_token = _sign_payload(payload)

    with pytest.raises(AppException) as exc_info:
        decode_cursor(
            malformed_token,
            expected_filter_hash=filter_hash,
        )

    assert exc_info.value.code == "INVALID_CURSOR"
