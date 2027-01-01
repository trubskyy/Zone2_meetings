# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Zone 2 Meeting: people take meetings while exercising at Zone 2 intensity. It ships as a **Telegram Mini App** and a **standalone web app** from one web codebase, with a community program ("Zone 2 Club") around it. Product and technical decisions live in `docs/`. Business, positioning, content and sales live in the separate company repo `~/Documents/Projects/zone2-company` (GitHub `trubskyy/zone2-company`); its `brain/product-facts.md` lists what's shipped, so update it when a feature ships. [docs/architecture.md](docs/architecture.md) is the source of truth for technical choices and a guide to all the code, and [docs/roadmap.md](docs/roadmap.md) has the current checklist. Update them when you change a decision.

## Commands

```bash
# backend/ (Python 3.11+)
pip install -e ".[dev]"
uvicorn app.main:create_app --factory --reload   # API on :8000; there is no module-level `app`
pytest                                           # all tests
pytest tests/test_meetings.py::test_live_room_shares_zone_not_bpm   # single test
python -m app.bot                                # Telegram bot (polling); use a separate test bot's token, because only one process may poll a bot
alembic revision --autogenerate -m "..."         # after changing models.py; see docs/deploy.md

# web/ (Node 18+)
npm install && npm run dev      # :5173, proxies /api (incl. WebSocket) to :8000
npm run typecheck               # tsc --noEmit; there are no web tests yet
```

Backend settings are env vars prefixed `Z2_` (see `backend/app/config.py`, `backend/.env.example`). Web settings are `VITE_*` (see `web/.env.example`).

## Architecture notes that span files

- **App factory:** `create_app(settings)` stores `settings`, a SQLAlchemy `sessionmaker` and the `LiveHub` on `app.state`. Dependencies (`get_db`, `get_settings_dep`) and the WebSocket handler read from `app.state`, never from module globals. That's how tests get an isolated in-memory DB (`sqlite://` with `StaticPool`) per test. `create_app` refuses to start with the default JWT secret unless `dev_login` is on.
- **Auth:** people sign in with Telegram or with a code by email (`login_codes.py`, `emails.py`; off without `Z2_RESEND_API_KEY`). `User.telegram_id` and `User.email` are both nullable, so anything that messages people must filter on `telegram_id > 0`. Never log an address or a code. `auth/telegram.py` verifies Mini App `initData` (secret = HMAC("WebAppData", token)) and Login Widget payloads (secret = SHA256(token)). Both upsert a `User` by `telegram_id` and return our own JWT. Dev login uses negative `telegram_id`s so it can't collide with real users.
- **Datetimes:** stored as **naive UTC** (`db.utcnow()`). The `UtcDatetime` type in `schemas.py` converts aware input to naive UTC and serializes with a `Z` suffix. Keep this convention; SQLite drops timezone info.
- **Live rooms:** `api/live.py` (WebSocket `/api/meetings/{id}/live?token=`) plus `live.py` (`LiveHub`, `LiveParticipant`). Time between readings is credited to the *previous* reading's zone, capped at `MAX_GAP_S`, and only from `WARM_UP` (10 min) before the start to `OVERTIME` (30 min) after the planned end, so clients must re-send readings periodically. `web/src/useLive.ts` does this every 3 s. Aggregates are written to `Attendance` only when a user's last socket disconnects. The hub is in-memory and single-process by design. The socket is accepted before rejecting with 4401/4403/4410 so browsers see the code; `useLive` doesn't retry those.
- **Consent and safety:** `app/consent.py`. Heart rate is processed only with explicit opt-in (`hr_consent_at` plus `hr_consent_version` matching `HR_CONSENT_VERSION`). Without it the live socket drops `hr` messages and `PATCH /me` refuses the heart-rate fields. Withdrawing erases them and `Attendance.avg_hr`, clears any live session (`LiveHub.withdraw_hr`), and keeps Zone 2 minutes; `_persist` re-checks consent when saving. The web app shows `Onboarding` until `safety_check_at` is set; self-check answers stay on the device and only the outcome (`easy_mode`) is sent. Consent and safety copy lives in `web/src/consentText.ts`; bump `HR_CONSENT_VERSION` when its substance changes. New endpoints that touch heart rate must check `has_hr_consent`; reads go through `consented_profile` and `shares_hr`.
- **Privacy rule:** others see a participant's *zone*, and BPM / `avg_hr` only if that user set `share_bpm`. Another person's minutes are never shown either, only totals, and `zone2_pct` goes only to the person it's about (`own_state()`). This is enforced in `LiveParticipant.public_state()` and `meeting_summary()`. Keep it when adding endpoints. Raw HR samples are never persisted.
- **Zones:** `zones.py` is pure. It uses Karvonen floors with a Tanaka max-HR estimate, measured `zone2_low/high` override with the ladder kept monotonic, and `EFFORT_ZONES` maps talk-test answers to zones for users without sensors.
- **Reminders:** `reminders.py` runs in the API process (started by `lifespan`, off with `dev_login`), not the bot, and must not poll: an always-awake Neon exceeds the free plan. It sleeps until the next session is due; anything that creates, moves or cancels a session must call `app.state.reminders.wake`. `Attendance.reminded_at` is claimed before sending. Never log Telegram error messages: they can contain the bot token.
- **Group messages:** `recap.py` writes the texts, the `reminders.py` loop posts them if `Z2_GROUP_CHAT_ID` is set, only for public sessions. A start message goes out with the reminders (`Meeting.announced_at` claimed first). The recap goes out 10 minutes after the planned end. First names only and only with `name_in_recap`, only the group's total minutes, and nothing if fewer than two people took part.
- **Streaks and weekly message:** `weekly.py`. Weeks are Monday to Sunday in UTC, by the session's start, and count only with at least `MIN_S` tracked. The `reminders.py` loop sends each person their own last week on Monday 08:00 UTC unless `weekly_message` is off; `User.week_told_at` is claimed first. `GET /me/progress` is only ever about the caller.
- **Attribution:** `sources.py`. The web app sends the link's `start` payload at sign-in; `src_<name>` is stored in `User.source` only when the user is created. Unknown payloads are ignored and must never block a sign-in. `start` isn't signed by Telegram, so keep it out of the Login Widget check.
- **Audio:** not hosted inside Telegram. A meeting has a `voice_link` (a Telegram group or voice-chat link). `_voice_link` in `api/meetings.py` fills in the community group for public sessions, never for private ones. Standalone audio (LiveKit) is planned, not built.
- **Web:** `telegram.ts` wraps the Mini App SDK so every call is safe outside Telegram. `heartRate.ts` uses Web Bluetooth (Heart Rate service 0x180D), which doesn't exist on iOS, so the talk-test UI must always remain a working fallback. Navigation is a `View` union in `App.tsx` with no router. Invite deep links use the payload `m<id>[_<invite_code>]` via `?startapp=` (Telegram) or `?start=` (web).
- **Schema changes:** Postgres is managed only by Alembic (`backend/migrations/`), applied by `python -m app.migrate` as Fly's release command. SQLite (local dev, tests) still uses `create_all`. Every change to `models.py` needs a migration that the previous release can run against; `tests/test_deploy.py::test_migrations_match_models` fails without one.
- **Deploy:** Fly.io plus Neon, one Docker image, two processes (`app`, `bot`), one machine each (`Dockerfile`, `fly.toml`, [docs/deploy.md](docs/deploy.md)). FastAPI serves the built web app when `Z2_WEB_DIST` is set. Don't scale out: `LiveHub` is in memory and only one process may poll the bot.

## Repo hygiene

The pre-rewrite prototype and business-plan drafts were deleted on 2026-11-15. They're in git history (last present in commit `71e3d24`) if ever needed. Don't revive them.
