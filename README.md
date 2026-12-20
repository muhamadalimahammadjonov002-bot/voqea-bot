# VOQEA

VOQEA is a Telegram Mini App and Telegram bot for moderated stories in Uzbek,
Russian, and English. FastAPI serves the API and (in production) the built
React app; the bot, publication/notification outbox worker, and contest
scheduler run in the same service.

## Requirements

- Python 3.12
- Node.js 22 and npm
- A Telegram bot token, numeric admin ID(s), and a channel where the bot can
  publish
- PostgreSQL for deployment; SQLite is supported for local development

## Local development

1. Create a Python environment, install dependencies, and configure the
   environment:

   ```powershell
   py -3.12 -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   Copy-Item .env.example .env
   ```

2. Set `BOT_TOKEN`, `ADMIN_IDS`, `CHANNEL_ID`, and `DATABASE_URL` in `.env`.
   Keep secrets out of source control. The default SQLite URL is suitable for
   a single local process.
3. Apply migrations and start the API/bot service:

   ```powershell
   alembic upgrade head
   uvicorn app.api:app --reload
   ```

   Without both webhook settings, the service uses Telegram long polling. Run
   only one polling process for a bot token. To use webhook mode, set both
   `TELEGRAM_WEBHOOK_URL` (the HTTPS public base URL) and
   `TELEGRAM_WEBHOOK_SECRET`.
4. In a separate terminal, install and start the Mini App:

   ```powershell
   cd frontend
   npm ci
   npm run dev
   ```

   Vite proxies `/api` to `http://127.0.0.1:8000`. Configure the app's public
   HTTPS URL with BotFather before testing inside Telegram.

The Mini App API requires `Authorization: tma <initData>` and validates the
Telegram signature and freshness on each API request. `GET /healthz` and the
Telegram webhook are the only other public service endpoints; static app files
are public and contain no user data. CORS accepts explicit HTTPS origins and
localhost development origins only.

Authors can set a 120-character profile display name and a per-story author
name, or submit anonymously. Referral rewards are uncapped per the requested
policy; a referred user qualifies once after joining the channel and taking a
story/reaction action. Contest awards require a net score of at least 3.

## Checks

Backend:

```powershell
ruff check .
mypy --strict
pytest
```

The configured 85% coverage threshold applies to `app.api`, `app.auth`,
`app.config`, and `app.models`. It is not a whole-repository coverage claim.

Frontend:

```powershell
cd frontend
npm ci
npm audit
npm run typecheck
npm run lint
npm test
npm run build
npx playwright install chromium
npm run test:e2e
```

GitHub Actions runs the backend checks, SQLite and PostgreSQL migration checks,
and the frontend type, lint, test, build, and Playwright checks on pushes and
pull requests.

## Deployment with Docker / Railway

The Dockerfile builds the Vite app, installs the Python service, runs Alembic
migrations, then starts one Uvicorn process. The service listens on Railway's
`PORT` (or port 8000 locally) and provides `/healthz` as its container
healthcheck.

1. Create a Railway project from the repository and add a PostgreSQL service.
2. Deploy using the repository Dockerfile.
3. Configure `BOT_TOKEN`, `ADMIN_IDS`, `CHANNEL_ID`, and the Railway PostgreSQL
   URL as `DATABASE_URL` (`postgresql+asyncpg://...`). Add a long random
   `TELEGRAM_WEBHOOK_SECRET` and set `TELEGRAM_WEBHOOK_URL` to the public
   Railway base URL to enable webhook delivery.
4. Set `CORS_ORIGINS` to the exact public app origin(s), without a wildcard.
   `SENTRY_DSN` is optional; when set, FastAPI errors are sent without default
   PII.
5. In BotFather, configure the Mini App URL to the deployed HTTPS origin and
   verify that the bot is an administrator in the publication channel.

The container applies migrations at startup. Use PostgreSQL for production;
SQLite is intended for local, single-process development. Live Telegram
delivery, Railway networking, and production credentials must be verified in
the target environment.

## Operational notes

- New stories enter moderation as pending. The bot's admin review actions
  approve or reject them; rejection reasons remain visible to the author.
- Referral points are awarded only once, after an invited user is a channel
  member and submits a story or reacts to one. The configured referral reward
  has no weekly cap, as requested.
- Contest prizes require at least 3 reactions. Five votes/reactions by the
  same account within 10 minutes are flagged to admins as suspicious; this is
  a review signal, not an automatic ban.
- Story submission and notifications use the database outbox so failed
  Telegram deliveries can retry independently of API requests.
- Long Telegram posts are split to fit message/caption limits.
- Story text is rendered as React text, not injected HTML.
- User export and account deletion are available from the profile screen.
- Contest voting eligibility is checked by the API against channel membership;
  Telegram membership and webhook behavior require a live-bot integration
  check before launch.
- The frontend exposes contest standings and story reactions. Contest creation
  and moderation are administrative API/bot operations, not Mini App screens.
