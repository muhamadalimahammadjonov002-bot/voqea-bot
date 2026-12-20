import json
import logging
import sys

from app.logging_config import JsonFormatter


def test_json_formatter_emits_structured_message_and_exception() -> None:
    try:
        raise ValueError("invalid input")
    except ValueError:
        record = logging.LogRecord(
            name="app.test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="Request failed for %s",
            args=("story",),
            exc_info=sys.exc_info(),
        )

    payload = json.loads(JsonFormatter().format(record))
    assert payload["level"] == "ERROR"
    assert payload["logger"] == "app.test"
    assert payload["message"] == "Request failed for story"
    assert "ValueError: invalid input" in payload["exception"]
