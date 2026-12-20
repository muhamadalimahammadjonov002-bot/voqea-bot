from datetime import UTC, datetime

import pytest

from app.pagination import InvalidCursor, StoryCursor, decode_cursor, encode_cursor


def test_story_cursor_round_trip() -> None:
    cursor = StoryCursor(
        sort="popular",
        story_id=10,
        score=1.5,
        as_of=datetime.now(UTC),
    )
    assert decode_cursor(encode_cursor(cursor), "popular") == cursor


@pytest.mark.parametrize(
    "values",
    [
        {"sort": "new", "story_id": 0, "created_at": datetime.now(UTC)},
        {"sort": "popular", "story_id": 1, "score": 1.0},
        {
            "sort": "popular",
            "story_id": 1,
            "score": 1.0,
            "as_of": datetime(2025, 1, 1),
        },
        {
            "sort": "new",
            "story_id": 1,
            "created_at": datetime.now(UTC),
            "as_of": datetime.now(UTC),
        },
        {"sort": "following", "story_id": 1},
    ],
)
def test_story_cursor_rejects_invalid_positions(values) -> None:
    with pytest.raises(ValueError):
        StoryCursor.model_validate(values)


@pytest.mark.parametrize(
    ("value", "expected_sort"),
    [
        ("not-base64!", "new"),
        ("", "new"),
        ("x" * 513, "new"),
        (
            encode_cursor(
                StoryCursor(
                    sort="new",
                    story_id=1,
                    created_at=datetime.now(UTC),
                )
            ),
            "following",
        ),
    ],
)
def test_decode_cursor_rejects_malformed_or_wrong_feed(
    value: str, expected_sort: str
) -> None:
    with pytest.raises(InvalidCursor):
        decode_cursor(value, expected_sort)
