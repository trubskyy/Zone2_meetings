# Deploy

Production is https://app.rozomove.com: Fly.io (app `zone2-club`, Virginia) with Neon Postgres. The DNS record is a CNAME to `zone2-club.fly.dev` in Cloudflare with the proxy off, so Fly can renew the certificate. One Docker image (`Dockerfile`) runs two processes, set up in `fly.toml`:

- `app`: the FastAPI API, which also serves the built web app on the same origin
- `bot`: the Telegram bot (polling)

**Run exactly one machine of each**, hence `--ha=false`. Live rooms live in process memory (`LiveHub`), and Telegram allows one poller per bot token. Scaling out needs Redis pub/sub and a webhook bot first (see `architecture.md`, "Scaling path").

## Deploying

By hand, from the repo root:

```bash
fly deploy --ha=false
fly logs
```

From GitHub: `.github/workflows/ci.yml` runs the backend tests, the migrations against a real Postgres, and the web build on every pull request and every push to `main`. After a push to `main` it also deploys, **once the `FLY_API_TOKEN` repository secret exists**. Until then the deploy job skips with a warning. To turn it on:

```bash
fly tokens create deploy -a zone2-club     # paste the result into the next command
gh secret set FLY_API_TOKEN
```

## Configuration

| What | Where |
|---|---|
| `Z2_DATABASE_URL` (Neon's direct connection string), `Z2_JWT_SECRET`, `Z2_TELEGRAM_BOT_TOKEN` | Fly secrets (`fly secrets set`). Changing the JWT secret signs everyone out. |
| `Z2_GROUP_URL` (community group link: in the `/start` reply, and the default voice chat of public sessions), `Z2_OLD_TELEGRAM_BOT_TOKEN` (a retired bot, which then replies "we've moved") | Fly secrets, optional |
| `Z2_GROUP_CHAT_ID` (numeric ID of the community group). The bot tells the group when a public session is about to start and posts a recap afterwards; without it, neither | Fly secret, optional. Add the bot to the group, send `/chatid` there, then `fly secrets set Z2_GROUP_CHAT_ID=<id>`. The ID changes if Telegram turns the group into a supergroup |
| `Z2_RESEND_API_KEY` (sign-in by email; without it the form isn't shown) | Fly secret, optional. See below |
| `Z2_WEB_APP_URL`, `Z2_TELEGRAM_APP_SHORT_NAME`, `Z2_CORS_ORIGINS`, `VITE_TELEGRAM_*` (public build args) | `fly.toml` |
| `Z2_WEB_DIST` | the Dockerfile |

`Z2_DEV_LOGIN` stays unset in production. Don't run the bot locally with the production token. On start the bot sets its own menu button, about text, description and commands (`backend/app/bot.py`).

BotFather: `/setdomain` allows the Login Widget on the domain, and `/newapp` registers the Mini App (its short name goes in `fly.toml`).

## Sign-in by email

Codes are sent through [Resend](https://resend.com) from `hello@rozomove.com` (`Z2_EMAIL_FROM`). To turn it on:

1. In Resend, add the domain `rozomove.com` and leave open and click tracking off.
2. Add the DNS records it shows in Cloudflare. They must not replace the existing MX and SPF records of `rozomove.com` itself, which forward `hello@`.
3. When Resend shows the domain as verified, create an API key with **Sending access** only, for this domain.
4. `fly secrets set Z2_RESEND_API_KEY=<key> -a zone2-club`, when nobody is in a session (it restarts the app).
5. Open the web app in a private window and sign in.

The free plan sends 100 emails a day. `Z2_EMAIL_DAILY_LIMIT` (90) stops us just before that; raise it after upgrading.

## Which channel brings people

Add `src_<name>` to a link. Names use letters, digits, `-` and `_`, up to 32 characters, and are stored in lower case.

| Opens | Link |
|---|---|
| The Mini App | `https://t.me/RozomoveBot/app?startapp=src_ig` |
| The bot chat | `https://t.me/RozomoveBot?start=src_ig` |
| The web app | `https://app.rozomove.com/?start=src_ig` |

Only the first sign-in counts. From the bot chat, the source is recorded if the person opens the app with the button in the `/start` reply, not with the menu button. Session links carry no source. Totals per source, without names:

```bash
fly ssh console -a zone2-club -C "python -m app.sources"
```

## Schema changes

Postgres is changed only by the Alembic migrations in `backend/migrations/`. After editing `app/models.py`:

```bash
cd backend
export Z2_DATABASE_URL=sqlite:///./migration-scratch.db   # a throwaway database, not your zone2.db
python -m app.migrate                                     # build the current schema
alembic revision --autogenerate -m "what changed"         # review the generated file
rm migration-scratch.db && unset Z2_DATABASE_URL
pytest                                                    # test_migrations_match_models fails if a migration is missing
```

Each deploy runs `python -m app.migrate` before the new version starts, and a failed migration stops the deploy. The old version keeps running against the new schema for a moment, so migrations must stay compatible with it: add columns as nullable or with a server default, and drop them one deploy after the code stops using them.

`app/migrate.py` also adopts databases from before Alembic (tables but no version stamp), such as the first production database. SQLite's `create_all` never alters existing tables, so after a schema change delete your local `zone2.db` and let the app recreate it.
