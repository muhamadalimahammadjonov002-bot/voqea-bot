import hashlib
import hmac
import json
from urllib.parse import urlencode

TEST_TOKEN = "123456:unit-test-token"


def build_init_data(
    *,
    auth_date: int = 1_700_000_000,
    user: dict[str, object] | None = None,
    token: str = TEST_TOKEN,
    changes: dict[str, str] | None = None,
    include_user: bool = True,
) -> str:
    fields = {
        "auth_date": str(auth_date),
        "query_id": "AAEAAExample",
    }
    if include_user:
        fields["user"] = json.dumps(
            user if user is not None else {
                "id": 42,
                "first_name": "Ali",
                "language_code": "uz",
            },
            separators=(",", ":"),
        )
    fields.update(changes or {})
    data_check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(fields.items())
    )
    secret_key = hmac.new(
        b"WebAppData", token.encode("utf-8"), hashlib.sha256
    ).digest()
    signature = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return urlencode([*fields.items(), ("hash", signature)])
