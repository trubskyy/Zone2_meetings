# Deploy

One Docker image (`Dockerfile`) holds everything: the built web app, the FastAPI API that serves it on the same origin, and the Telegram bot running inside the API process. On start it runs `alembic upgrade head`, then uvicorn.

**Run exactly one instance.** The workflow deploys with `--ha=false` for this reason. Live rooms live in process memory (`LiveHub`), and Telegram allows only one process to poll a bot token. Scaling out needs Redis pub/sub and a webhook bot first (see `architecture.md`, "Scaling path").

## How it deploys

`.github/workflows/ci.yml` runs the backend tests, the migrations against a real Postgres, and the web build on every pull request and push. On a push to `main` it then:

1. creates the Fly app if it doesn't exist (name from the `FLY_APP` repository variable, default `zone2-club`);
2. copies `DATABASE_URL` and `TELEGRAM_BOT_TOKEN` from GitHub secrets into Fly secrets, and generates `Z2_JWT_SECRET` on Fly the first time (never stored in GitHub; changing it signs everyone out);
3. runs `flyctl deploy --remote-only --ha=false` (one machine, built on Fly's builder);
4. checks `https://<app>.fly.dev/api/health`.

If a secret is missing, the deploy job skips with a warning instead of failing.

## One-time setup

| Step | Where | Result |
|---|---|---|
| 1. Create a bot | Telegram, @BotFather, `/newbot` | bot token and username |
| 2. Create a Postgres database | [Neon](https://neon.tech) (free tier), region AWS London `eu-west-2` | connection string `postgresql://…` |
| 3. Create a Fly.io account and add a card | [fly.io](https://fly.io) | one `shared-cpu-1x` machine costs a few dollars a month |
| 4. Create a Fly token | Fly dashboard, Account, Access Tokens, or `fly tokens create org` | the token |
| 5. Add **secrets** | GitHub repo, Settings, Secrets and variables, Actions, *Secrets* | `FLY_API_TOKEN`, `DATABASE_URL`, `TELEGRAM_BOT_TOKEN` |
| 6. Add **variables** (public) | same page, *Variables* | `TELEGRAM_BOT_USERNAME` (without @); later `TELEGRAM_APP_SHORT_NAME`; `FLY_APP` only if `zone2-club` is taken |
| 7. Deploy | merge to `main`, or Actions, CI and deploy, *Run workflow* on `main` | live at `https://<app>.fly.dev` |

## Environment reference

| Variable | Set by |
|---|---|
| `Z2_DATABASE_URL`, `Z2_TELEGRAM_BOT_TOKEN` | the workflow, from GitHub secrets |
| `Z2_JWT_SECRET` | the workflow, generated once on Fly |
| `Z2_WEB_APP_URL` | the workflow (`https://<app>.fly.dev`); the bot's Open button uses it |
| `PORT`, `Z2_RUN_BOT=true`, `Z2_CORS_ORIGINS=[]` | `fly.toml` |
| `Z2_STATIC_DIR` | the Dockerfile |
| `VITE_TELEGRAM_BOT_USERNAME`, `VITE_TELEGRAM_APP_SHORT_NAME` | the workflow, from GitHub variables, as build args |

`Z2_DEV_LOGIN` stays off in production. Any `postgres://` or `postgresql://` URL works; the app adds the driver itself.

## Deploying by hand (fallback)

```bash
fly auth login
fly apps create zone2-club
fly secrets set --app zone2-club Z2_DATABASE_URL='postgres://…' Z2_TELEGRAM_BOT_TOKEN='…' \
  Z2_JWT_SECRET="$(openssl rand -base64 48)"
fly deploy --app zone2-club --ha=false --env Z2_WEB_APP_URL=https://zone2-club.fly.dev \
  --build-arg VITE_TELEGRAM_BOT_USERNAME=<bot>
```

## Telegram setup (BotFather)

1. `/setdomain` on the bot: your app's domain, so the Login Widget works on the website.
2. `/newapp`: create the Mini App with URL `https://<app>.fly.dev`. Put the short name in the `TELEGRAM_APP_SHORT_NAME` repository variable and rerun the workflow.
3. Optional: `/setcommands` with `start - Open Zone 2 Club` and `sessions - Upcoming sessions`.
4. Send `/start` to the bot and tap **Open**.

## Schema changes

Postgres is changed only by Alembic migrations in `backend/migrations/`. After editing `app/models.py`:

```bash
cd backend
alembic revision --autogenerate -m "what changed"   # against a DB at the current head
# review the generated file, then
pytest                                              # test_migrations_match_models fails if a migration is missing
```

The next deploy applies it on start. Local SQLite and tests still use `create_all`.
