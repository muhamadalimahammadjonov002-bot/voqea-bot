from urllib.parse import parse_qsl, urlencode

import pytest

from app.auth import InvalidInitData, verify_init_data
from tests.auth_utils import TEST_TOKEN


def test_verifies_signed_telegram_init_data(make_init_data) -> None:
    user = verify_init_data(
        make_init_data(auth_date=1_700_000_000), TEST_TOKEN, now=1_700_000_100
    )
    assert user.id == 42
    assert user.first_name == "Ali"
    assert user.language_code == "uz"


@pytest.mark.parametrize(
    "changes",
    [
        {"user": '{"id":999,"first_name":"forged"}'},
        {"query_id": "tampered"},
    ],
)
def test_rejects_tampered_signed_fields(make_init_data, changes) -> None:
    data = make_init_data(auth_date=1_700_000_000)
    fields = dict(parse_qsl(data))
    fields.update(changes)
    tampered = urlencode(fields)
    with pytest.raises(InvalidInitData):
        verify_init_data(tampered, TEST_TOKEN, now=1_700_000_100)


def test_rejects_expired_auth_date(make_init_data) -> None:
    data = make_init_data(auth_date=1_699_900_000)
    with pytest.raises(InvalidInitData, match="expired"):
        verify_init_data(data, TEST_TOKEN, now=1_700_000_000, max_age_seconds=300)


def test_rejects_future_auth_date(make_init_data) -> None:
    data = make_init_data(auth_date=1_700_000_031)
    with pytest.raises(InvalidInitData, match="expired"):
        verify_init_data(data, TEST_TOKEN, now=1_700_000_000)


@pytest.mark.parametrize(
    ("data", "token"),
    [
        ("", TEST_TOKEN),
        ("auth_date=1&auth_date=2", TEST_TOKEN),
        ("not-a-query", TEST_TOKEN),
        ("auth_date=1&hash=invalid", TEST_TOKEN),
        ("auth_date=1&hash=" + "a" * 64, ""),
    ],
)
def test_rejects_invalid_envelopes(data: str, token: str) -> None:
    with pytest.raises(InvalidInitData):
        verify_init_data(data, token, now=1_700_000_000)


def test_rejects_missing_or_invalid_user(make_init_data) -> None:
    for data in (
        make_init_data(auth_date=1_700_000_000, include_user=False),
        make_init_data(
            auth_date=1_700_000_000, user={"first_name": "No id"}
        ),
        make_init_data(
            auth_date=1_700_000_000, user={"id": 0, "first_name": "Invalid"}
        ),
    ):
        with pytest.raises(InvalidInitData):
            verify_init_data(data, TEST_TOKEN, now=1_700_000_000)


def test_rejects_init_data_over_size_limit(make_init_data) -> None:
    data = make_init_data(auth_date=1_700_000_000) + ("x" * 16_384)
    with pytest.raises(InvalidInitData):
        verify_init_data(data, TEST_TOKEN, now=1_700_000_000)
