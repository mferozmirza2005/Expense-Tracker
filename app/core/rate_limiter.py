import hashlib

from redis.asyncio import Redis


LOGIN_RATE_LIMIT_SCRIPT = """
local current = redis.call("INCR", KEYS[1])

if current == 1 then
    redis.call("EXPIRE", KEYS[1], ARGV[1])
end

local ttl = redis.call("TTL", KEYS[1])

return {current, ttl}
"""


def get_login_rate_limit_key(email: str) -> str:
    normalized_email = email.strip().lower()

    email_hash = hashlib.sha256(
        normalized_email.encode("utf-8")
    ).hexdigest()

    return f"login_failures:{email_hash}"


async def register_login_attempt(
    redis: Redis,
    email: str,
    window_seconds: int,
) -> tuple[int, int]:

    key = get_login_rate_limit_key(email)

    result = await redis.eval(
        LOGIN_RATE_LIMIT_SCRIPT,
        1,
        key,
        window_seconds,
    )

    attempts = int(result[0])
    ttl = max(int(result[1]), 1)

    return attempts, ttl


async def reset_login_attempts(
    redis: Redis,
    email: str,
) -> None:

    key = get_login_rate_limit_key(email)

    await redis.delete(key)
