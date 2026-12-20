import time
from urllib.parse import parse_qsl, urlencode

from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.api import create_app
from app.auth import verify_init_data
from app.config import Settings
from tests.auth_utils import TEST_TOKEN


async def test_healthcheck_is_available_without_telegram_auth(
    settings: Settings,
    tmp_path,
) -> None:
    app_settings = settings.model_copy(
        update={
            "database_url": (
                f"sqlite+aiosqlite:///{(tmp_path / 'health.db').as_posix()}"
            )
        }
    )
    app = create_app(app_settings, enable_bot=False)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_healthcheck_is_unavailable_without_a_started_database(
    settings: Settings,
) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings, enable_bot=False)),
        base_url="http://testserver",
    ) as client:
        response = await client.get("/healthz")
    assert response.status_code == 503


async def test_frontend_assets_are_public_but_api_still_requires_auth(
    settings: Settings,
    tmp_path,
) -> None:
    frontend_dir = tmp_path / "dist"
    assets_dir = frontend_dir / "assets"
    assets_dir.mkdir(parents=True)
    (frontend_dir / "index.html").write_text("<main>VOQEA</main>", encoding="utf-8")
    (assets_dir / "app.css").write_text("body { color: red; }", encoding="utf-8")
    app = create_app(
        settings,
        enable_bot=False,
        frontend_dir=frontend_dir,
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        page = await client.get("/")
        asset = await client.get("/assets/app.css")
        protected_api = await client.get("/api/v1/session")
    assert page.status_code == 200
    assert "VOQEA" in page.text
    assert asset.status_code == 200
    assert asset.text == "body { color: red; }"
    assert protected_api.status_code == 401


async def test_application_lifespan_initializes_and_disposes_api_engine(
    settings: Settings,
    tmp_path,
) -> None:
    app_settings = settings.model_copy(
        update={
            "database_url": (
                f"sqlite+aiosqlite:///{(tmp_path / 'lifespan.db').as_posix()}"
            )
        }
    )
    app = create_app(app_settings, enable_bot=False)

    async with app.router.lifespan_context(app):
        async with app.state.session_factory() as session:
            result = await session.execute(text("SELECT 1"))
            assert result.scalar_one() == 1


async def test_api_requires_telegram_authorization(settings: Settings) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings)), base_url="http://testserver"
    ) as client:
        response = await client.get("/api/v1/session")
    assert response.status_code == 401
    assert response.json() == {"detail": "Valid Telegram authentication required"}


async def test_all_non_health_routes_require_telegram_authorization(
    settings: Settings,
) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings)), base_url="http://testserver"
    ) as client:
        response = await client.get("/not-a-public-route")
    assert response.status_code == 401


async def test_story_route_returns_service_unavailable_without_database(
    settings: Settings, make_init_data
) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings, enable_bot=False)),
        base_url="http://testserver",
    ) as client:
        response = await client.get(
            "/api/v1/stories",
            headers={
                "Authorization": f"tma {make_init_data(auth_date=int(time.time()))}"
            },
        )
    assert response.status_code == 503


async def test_api_returns_verified_telegram_user(settings, make_init_data) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings)), base_url="http://testserver"
    ) as client:
        response = await client.get(
            "/api/v1/session",
            headers={
                "Authorization": (
                    "tma "
                    + make_init_data(
                        auth_date=int(time.time()),
                        user={
                            "id": 42,
                            "first_name": "Ali",
                            "is_premium": True,
                        },
                        token=TEST_TOKEN,
                    )
                )
            },
        )
    assert response.status_code == 200
    assert response.json()["id"] == 42
    assert response.json()["first_name"] == "Ali"
    assert "is_premium" not in response.json()


async def test_telegram_webhook_checks_secret_and_dispatches_update() -> None:
    settings = Settings(
        bot_token=TEST_TOKEN,
        admin_ids={123},
        telegram_webhook_url="https://bot.example",
        telegram_webhook_secret="test_webhook_secret",
    )
    app = create_app(settings, enable_bot=False)
    app.state.bot = object()

    class FakeDispatcher:
        def __init__(self) -> None:
            self.updates = []

        async def feed_update(self, bot, update) -> None:
            self.updates.append(update)

    dispatcher = FakeDispatcher()
    app.state.dispatcher = dispatcher
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        denied = await client.post("/telegram/webhook", json={"update_id": 1})
        accepted = await client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "test_webhook_secret"},
            json={"update_id": 1},
        )
    assert denied.status_code == 403
    assert accepted.status_code == 200
    assert accepted.json() == {"ok": True}
    assert dispatcher.updates[0].update_id == 1


async def test_api_rejects_forged_and_expired_init_data(
    settings, make_init_data
) -> None:
    expired = make_init_data(auth_date=1)
    forged_fields = dict(parse_qsl(make_init_data(auth_date=int(time.time()))))
    forged_fields["user"] = '{"id":999,"first_name":"Forged"}'
    forged = urlencode(forged_fields)
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings)), base_url="http://testserver"
    ) as client:
        for data in (expired, forged):
            response = await client.get(
                "/api/v1/session", headers={"Authorization": f"tma {data}"}
            )
            assert response.status_code == 401


async def test_api_requires_exact_tma_scheme(settings) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings)), base_url="http://testserver"
    ) as client:
        response = await client.get(
            "/api/v1/session", headers={"Authorization": "Bearer arbitrary"}
        )
    assert response.status_code == 401


async def test_cors_preflight_only_allows_configured_origin(settings) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings)), base_url="http://testserver"
    ) as client:
        response = await client.options(
            "/api/v1/session",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
        denied = await client.options(
            "/api/v1/session",
            headers={
                "Origin": "https://untrusted.example",
                "Access-Control-Request-Method": "GET",
            },
        )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-origin" not in denied.headers


async def test_verify_helper_is_used_by_request_auth(settings, make_init_data) -> None:
    now = int(time.time())
    data = make_init_data(auth_date=now)
    assert verify_init_data(data, TEST_TOKEN, now=now).id == 42
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings)), base_url="http://testserver"
    ) as client:
        response = await client.get(
            "/api/v1/session", headers={"Authorization": f"tma {data}"}
        )
    assert response.status_code == 200
