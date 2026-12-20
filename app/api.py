import asyncio
import hmac
import importlib
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.staticfiles import StaticFiles

from app.auth import TelegramWebAppUser, require_telegram_auth
from app.config import Settings, load_cors_origins, load_settings
from app.engine import create_async_engine_for_url
from app.logging_config import configure_logging
from app.outbox import NotificationWorker
from app.rate_limit import InMemoryRateLimiter
from app.routes import router

logger = logging.getLogger(__name__)


def _log_background_task_failure(task: asyncio.Task[Any]) -> None:
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.error(
            "Application background task failed",
            exc_info=(type(error), error, error.__traceback__),
        )


def _start_background_task(
    coroutine: Coroutine[Any, Any, Any],
) -> asyncio.Task[Any]:
    task = asyncio.create_task(coroutine)
    task.add_done_callback(_log_background_task_failure)
    return task


def create_app(
    settings: Settings | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    channel_membership_verifier: Callable[[int], Awaitable[bool]] | None = None,
    *,
    enable_bot: bool = True,
    frontend_dir: Path | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        runtime_settings = settings or load_settings()
        configure_logging()
        if runtime_settings.sentry_dsn:
            import sentry_sdk
            from sentry_sdk.integrations.fastapi import FastApiIntegration

            sentry_sdk.init(
                dsn=runtime_settings.sentry_dsn,
                integrations=[FastApiIntegration()],
                send_default_pii=False,
            )
        application.state.settings = runtime_settings
        engine = None
        legacy_db: Any = None
        bot: Any = None
        dispatcher: Any = None
        background_tasks: list[asyncio.Task[Any]] = []
        if application.state.session_factory is None:
            engine = create_async_engine_for_url(runtime_settings.database_url)
            application.state.session_factory = async_sessionmaker(
                engine, expire_on_commit=False, class_=AsyncSession
            )
        try:
            if enable_bot:
                bot_runtime = importlib.import_module("app.bot_runtime")
                database_class = importlib.import_module("app.db").Database
                background = importlib.import_module("app.background")
                legacy_db = database_class(runtime_settings.database_url)
                bot, dispatcher = bot_runtime.build_bot_runtime(
                    runtime_settings, legacy_db
                )
                application.state.bot = bot
                application.state.dispatcher = dispatcher
                application.state.channel_membership_verifier = (
                    channel_membership_verifier
                    or bot_runtime.membership_verifier(bot, runtime_settings.channel_id)
                )
                worker = NotificationWorker(bot, legacy_db.sessions)
                background_tasks.append(_start_background_task(worker.run()))
                background_tasks.append(
                    _start_background_task(
                        background.run_contest_scheduler(legacy_db)
                    )
                )
                if runtime_settings.telegram_webhook_url is not None:
                    if runtime_settings.telegram_webhook_secret is None:
                        raise RuntimeError(
                            "Webhook URL is configured without its secret token"
                        )
                    webhook_url = (
                        runtime_settings.telegram_webhook_url.rstrip("/")
                        + "/telegram/webhook"
                    )
                    await bot.set_webhook(
                        webhook_url,
                        secret_token=runtime_settings.telegram_webhook_secret.get_secret_value(),
                        allowed_updates=dispatcher.resolve_used_update_types(),
                    )
                else:
                    background_tasks.append(
                        _start_background_task(
                            dispatcher.start_polling(bot, handle_signals=False)
                        )
                    )
            yield
        finally:
            for task in background_tasks:
                task.cancel()
            await asyncio.gather(
                *background_tasks, return_exceptions=True
            )
            if legacy_db is not None:
                await legacy_db.close()
            if bot is not None:
                await bot.session.close()
            if engine is not None:
                await engine.dispose()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.settings = settings
    app.state.session_factory = session_factory
    app.state.channel_membership_verifier = channel_membership_verifier
    app.state.bot = None
    app.state.dispatcher = None
    app.state.rate_limiter = InMemoryRateLimiter()
    static_dir = frontend_dir or Path(__file__).resolve().parents[1] / "frontend" / "dist"
    frontend_index = static_dir / "index.html"
    assets_dir = static_dir / "assets"
    if assets_dir.is_dir():
        app.mount(
            "/assets",
            StaticFiles(directory=assets_dir),
            name="frontend-assets",
        )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins if settings else load_cors_origins(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.middleware("http")(require_telegram_auth)
    app.include_router(router, prefix="/api/v1")

    @app.post("/telegram/webhook", include_in_schema=False)
    async def telegram_webhook(request: Request) -> dict[str, bool]:
        runtime_settings = cast(Settings | None, request.app.state.settings)
        bot = cast(Any, request.app.state.bot)
        dispatcher = cast(Any, request.app.state.dispatcher)
        if (
            runtime_settings is None
            or runtime_settings.telegram_webhook_secret is None
            or bot is None
            or dispatcher is None
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Webhook is not configured",
            )
        received_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        expected_secret = runtime_settings.telegram_webhook_secret.get_secret_value()
        if not hmac.compare_digest(received_secret, expected_secret):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid webhook secret",
            )
        try:
            payload = await request.json()
            update_type = importlib.import_module("aiogram.types").Update
            update = update_type.model_validate(payload, context={"bot": bot})
        except (json.JSONDecodeError, UnicodeDecodeError, ValidationError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Telegram update",
            ) from exc
        await dispatcher.feed_update(bot, update)
        return {"ok": True}

    @app.get("/healthz")
    async def healthcheck(request: Request) -> dict[str, str]:
        session_factory = cast(
            async_sessionmaker[AsyncSession] | None,
            request.app.state.session_factory,
        )
        if session_factory is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database is not ready",
            )
        try:
            async with session_factory() as session:
                await session.execute(text("SELECT 1"))
        except SQLAlchemyError as exc:
            logger.exception("Healthcheck database query failed")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database is unavailable",
            ) from exc
        return {"status": "ok"}

    @app.get("/api/v1/session", response_model=TelegramWebAppUser)
    async def current_session(request: Request) -> TelegramWebAppUser:
        return cast(TelegramWebAppUser, request.state.telegram_user)

    @app.get("/", include_in_schema=False)
    async def frontend_index_response() -> FileResponse:
        if not frontend_index.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Frontend build is not available",
            )
        response = FileResponse(frontend_index)
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return response

    @app.get("/voqea-logo-square.jpg", include_in_schema=False)
    async def voqea_square_logo() -> FileResponse:
        logo = static_dir / "voqea-logo-square.jpg"
        if not logo.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Logo is not available",
            )
        return FileResponse(logo, media_type="image/jpeg")

    return app


app = create_app()
