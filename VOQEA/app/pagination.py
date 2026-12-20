import base64
import binascii
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ValidationError, model_validator


class InvalidCursor(ValueError):
    pass


class StoryCursor(BaseModel):
    sort: Literal["new", "popular", "following"]
    story_id: int
    created_at: datetime | None = None
    score: float | None = None
    as_of: datetime | None = None

    @model_validator(mode="after")
    def validate_position(self) -> "StoryCursor":
        if self.story_id < 1:
            raise ValueError("Cursor story id must be positive")
        if self.sort == "popular":
            if self.score is None or self.as_of is None:
                raise ValueError("Popularity cursor requires a score and timestamp")
            if self.as_of.tzinfo is None:
                raise ValueError("Popularity cursor timestamp must include a timezone")
        elif self.created_at is None:
            raise ValueError("Feed cursor requires a timestamp")
        elif self.as_of is not None:
            raise ValueError("Non-popularity cursor cannot include an anchor timestamp")
        return self


def encode_cursor(cursor: StoryCursor) -> str:
    encoded = base64.urlsafe_b64encode(cursor.model_dump_json().encode("utf-8"))
    return encoded.decode("ascii").rstrip("=")


def decode_cursor(value: str, expected_sort: str) -> StoryCursor:
    if not value or len(value) > 512:
        raise InvalidCursor("Invalid cursor")
    try:
        padded = value + ("=" * (-len(value) % 4))
        raw = base64.b64decode(padded, altchars=b"-_", validate=True)
        cursor = StoryCursor.model_validate_json(raw)
    except (binascii.Error, ValueError, ValidationError) as exc:
        raise InvalidCursor("Invalid cursor") from exc
    if cursor.sort != expected_sort:
        raise InvalidCursor("Cursor does not match the requested feed")
    return cursor
