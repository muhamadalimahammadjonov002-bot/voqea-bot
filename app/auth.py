import hashlib
import hmac
import json
import re
import time
from typing import cast
from urllib.parse import parse_qsl

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.config import Settings, load_settings
from app.rate_limit import InMemoryRateLimiter

_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_MAX_INIT_DATA_LENGTH = 16_384
_FUTURE_CLOCK_SKEW_SECONDS = 30


class InvalidInitData(ValueError):
    pass


class TelegramWebAppUser(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    first_name: str
    last_name: str | None = None
    username: str | None = None
    language_code: str | None = None

    @field_validator("id")
    @classmethod
    def validate_id(cls, user_id: int) -> int:
        if user_id < 1:
            raise ValueError("Telegram user id must be positive")
        return user_id


def verify_init_data(
    init_data: str,
    bot_token: str,
    *,
    now: int | None = None,
    max_age_seconds: int = 86_400,
) -> TelegramWebAppUser:
    if not init_data or len(init_data) > _MAX_INIT_DATA_LENGTH or not bot_token:
        raise InvalidInitData("Invalid Telegram initData")

    try:
        pairs = parse_qsl(
            init_data,
            keep_blank_values=True,
            strict_parsing=True,
            max_num_fields=100,
        )
    except ValueError as exc:
        raise InvalidInitData("Invalid Telegram initData") from exc

    fields: dict[str, str] = {}
    for key, value in pairs:
        if key in fields:
            raise InvalidInitData("Duplicate Telegram initData field")
        fields[key] = value

    received_hash = fields.pop("hash", "")
    if not _HASH_PATTERN.fullmatch(received_hash):
        raise InvalidInitData("Invalid Telegram initData hash")

    data_check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(fields.items())
    )
    secret_key = hmac.new(
        b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256
    ).digest()
    expected_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(received_hash, expected_hash):
        raise InvalidInitData("Telegram initData signature mismatch")

    try:
        auth_date = int(fields["auth_date"])
    except (KeyError, ValueError) as exc:
        raise InvalidInitData("Invalid Telegram auth_date") from exc
    current_time = int(time.time()) if now is None else now
    age = current_time - auth_date
    if age > max_age_seconds or age < -_FUTURE_CLOCK_SKEW_SECONDS:
        raise InvalidInitData("Telegram initData has expired")

    raw_user = fields.get("user")
    if raw_user is None:
        raise InvalidInitData("Telegram user is missing")
    try:
        user_data = json.loads(raw_user)
        return TelegramWebAppUser.model_validate(user_data)
    except (json.JSONDecodeError, ValidationError, TypeError) as exc:
        raise InvalidInitData("Invalid Telegram user data") from exc


async def require_telegram_auth(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    if (
        request.url.path in {"/healthz", "/telegram/webhook", "/"}
        or request.url.path.startswith("/assets/")
        or request.url.path in {
            "/voqea-logo-square.jpg",
            "/voqea-logo.jpg",
        }
        or request.method == "OPTIONS"
    ):
        return await call_next(request)
    if (
        request.method == "GET"
        and request.url.path in {"/api/v1/stories", "/api/v1/contests/active"}
    ):
        authorization = request.headers.get("authorization", "")
        parts = authorization.split(maxsplit=1)
        if len(parts) == 2 and parts[0].lower() == "tma":
            settings: Settings | None = request.app.state.settings
            if settings is None:
                settings = load_settings()
            try:
                request.state.telegram_user = verify_init_data(
                    parts[1],
                    settings.bot_token.get_secret_value(),
                    max_age_seconds=settings.telegram_init_data_max_age_seconds,
                )
            except InvalidInitData:
                pass
        return await call_next(request)

    authorization = request.headers.get("authorization", "")
    parts = authorization.split(maxsplit=1)
    if len(parts) != 2 or parts[0].lower() != "tma":
        return JSONResponse(
            {"detail": "Valid Telegram authentication required"}, status_code=401
        )

    settings: Settings | None = request.app.state.settings
    if settings is None:
        settings = load_settings()
    try:
        request.state.telegram_user = verify_init_data(
            parts[1],
            settings.bot_token.get_secret_value(),
            max_age_seconds=settings.telegram_init_data_max_age_seconds,
        )
    except InvalidInitData:
        return JSONResponse(
            {"detail": "Valid Telegram authentication required"}, status_code=401
        )

    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        limiter = request.app.state.rate_limiter
        telegram_user = cast(TelegramWebAppUser, request.state.telegram_user)
        allowed = await cast(InMemoryRateLimiter, limiter).allow(
            telegram_user.id,
            settings.api_requests_per_minute,
        )
        if not allowed:
            return JSONResponse(
                {"detail": "Rate limit exceeded"},
                status_code=429,
                headers={"Retry-After": "60"},
            )

    return await call_next(request)
