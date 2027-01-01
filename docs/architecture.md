# Architecture

How the code works, and why it is built this way. This is the source of truth for technical decisions: update it when one changes.

**Contents:** [The big picture](#the-big-picture) · [Decisions](#decisions) · [Repo map](#repo-map) · [Backend](#backend) · [Web app](#web-app) · [What happens when…](#what-happens-when) · [Data model](#data-model) · [HTTP API](#http-api) · [Live protocol](#live-protocol) · [Rules that must hold](#rules-that-must-hold) · [Tests](#tests) · [Making a change](#making-a-change) · [Known gaps](#known-gaps) · [Scaling path](#scaling-path-only-when-needed)

## The big picture

People take meetings while exercising at an easy pace (Zone 2). The app lists sessions, lets people join, and shows each person's effort zone live. The talking happens in a Telegram voice chat, which we don't host.

```mermaid
flowchart LR
  subgraph P["Phone or browser"]
    W["Web app<br/>React"]
    T["Telegram"]
  end
  subgraph F["Fly.io"]
    A["app process<br/>FastAPI, live rooms, reminders"]
    B["bot process<br/>start and sessions commands"]
  end
  D[("Neon Postgres")]
  R["Resend<br/>email"]
  W -- "HTTP and WebSocket" --> A
  T -- "opens as Mini App" --> W
  T <-- "commands, polling" --> B
  A -- "reminders" --> T
  A -- "sign-in codes" --> R
  A --> D
  B --> D
```

There are three pieces of code:

- **Web app** (`web/`): one React app. It runs inside Telegram as a Mini App and in a normal browser.
- **API** (`backend/app/`, the `app` process): stores users and sessions, runs the live rooms, sends reminders, and serves the built web app.
- **Bot** (`backend/app/bot.py`, the `bot` process): answers commands in Telegram. It shares the database with the API, but the two processes never talk to each other directly.

## Decisions

| # | Decision | Why |
|---|---|---|
| 1 | **One web front end** (React + TypeScript + Vite) runs as the Telegram Mini App *and* the standalone PWA. | One codebase serves both surfaces. Telegram Mini Apps are web pages. |
| 2 | **Python backend: FastAPI + SQLAlchemy 2.** SQLite in development, Postgres in production. | It's async, so WebSockets fit naturally. It keeps the team's Python knowledge. Managed Postgres (Neon or Supabase) works as-is. |
| 3 | **Two ways to sign in, Telegram or email, and no passwords.** In the Mini App we verify `initData`. In a browser it's the Telegram Login Widget or a six-digit code sent by email. The server then issues its own JWT. | Telegram gives the same user on both surfaces; email lets in people without Telegram. A code rather than a link, because links open in the mail app's own browser and mail scanners can use them up. |
| 4 | **Audio isn't ours inside Telegram.** A meeting stores a `voice_link` to a Telegram group voice chat. Public sessions use the community group (`Z2_GROUP_URL`) unless the host names their own group or turns voice chat off; private sessions never fall back to it, because anyone in that group could walk in. Standalone audio (LiveKit) comes in a later phase. | The Bot API appears not to let bots start or join voice chats, and Telegram's native voice chat is free and reliable. |
| 5 | **Live zone data goes over a WebSocket per meeting.** State lives in process memory (`LiveHub`); session totals are written to the DB when someone leaves. | This is the simplest thing that works on one server. Swap in Redis pub/sub when we run more than one. |
| 6 | **Heart rate comes from the client.** Sources in order of priority: (a) Web Bluetooth heart-rate strap on desktop Chrome or Android Chrome; (b) self-reported effort or talk test; (c) later, a native companion for iOS, HealthKit and Wear. Garmin, Strava and Apple cloud APIs are used **only for after-session recaps**. | Cloud fitness APIs aren't real-time. iOS web views (including Telegram's) have no Web Bluetooth. |
| 7 | **Zones are personal.** Default zones use the Karvonen method (percent of heart-rate reserve) with an age-based max-HR estimate (Tanaka formula). Users can override the Zone 2 bounds with lab or field test results. | Fixed BPM cutoffs are wrong for most people. |
| 8 | **Privacy by default.** Other participants see your *zone*; your BPM is shown only if you set `share_bpm`. | Heart rate is health data, and showing it to coworkers raises workplace-surveillance concerns. |
| 9 | **Hosting: Fly.io plus Neon Postgres.** The API serves the built web app from the same origin; the bot runs as a second process. Exactly one machine of each. Alembic migrates Postgres before each release. See `deploy.md`. | One domain means no CORS setup. `LiveHub` is in-memory and Telegram allows one poller per token, so neither can be scaled out yet. |
| 10 | **Heart rate needs explicit, versioned consent; the safety self-check stays on the device.** Without consent the server drops BPM and refuses heart-rate profile fields; withdrawing erases them, including in a live session. Self-check answers are never sent, only the outcome (`easy_mode`: walking and the talk test by default). | Heart rate is GDPR special-category data (Art. 9 explicit consent). Storing self-check answers would be more health data than we need. |
| 11 | **Session reminders are sent by the API process, not the bot.** `ReminderScheduler` sleeps until 15 minutes before the next session, and creating a session wakes it. `Attendance.reminded_at` is claimed before sending, so nobody gets two. | Polling from the bot would keep Neon awake all month, beyond the free plan's 100 compute hours. Like `LiveHub`, it relies on one API process. |
| 12 | **Email goes through Resend, behind one small file** (`emails.py`). It is off until `Z2_RESEND_API_KEY` is set. | Free for 100 emails a day, and easy to swap. Resend stores message content in the US. |

## Repo map

```
backend/
  app/
    main.py         builds the API: settings, database, live hub, reminders, routes
    config.py       settings, from Z2_* environment variables
    db.py           database engine, sessions, utcnow()
    models.py       tables: User, LoginCode, Meeting, Attendance
    schemas.py      shapes of requests and responses, and their validation
    auth/
      telegram.py   checks that a sign-in really comes from Telegram
      tokens.py     our own login tokens (JWT), and current_user
    api/
      auth.py       sign-in routes
      users.py      profile, safety check, heart-rate consent
      meetings.py   list, create, join, leave, summary
      public.py     upcoming sessions for rozomove.com, without signing in
      live.py       the live room's WebSocket
    login_codes.py  sign-in codes by email: making, checking, limits
    emails.py       sends email through Resend
    live.py         LiveHub: who is in which room, and their zone minutes
    zones.py        heart-rate zone maths, no I/O
    consent.py      heart-rate consent rules
    reminders.py    Telegram messages: reminders 15 minutes before, and cancelled sessions
    recap.py        texts for the group: a session is about to start, and its recap
    weekly.py       your own weeks: streak, and the text of the Monday message
    links.py        links into Telegram
    sources.py      which channel brought people: src_<name> links and the report
    bot.py          the Telegram bot
    migrate.py      brings the database schema up to date on deploy
  migrations/       Alembic migrations, for Postgres
  tests/
web/
  index.html        loads the Telegram SDK and the app
  src/
    main.tsx        starts the app
    App.tsx         sign-in, onboarding, and which screen is shown
    api.ts          every HTTP call, and the login token
    telegram.ts     everything that touches the Telegram SDK
    useLive.ts      connection to a live room
    heartRate.ts    Bluetooth heart-rate straps
    zones.ts        labels and coaching lines for zones
    consentText.ts  safety and consent wording
    types.ts        TypeScript copies of the API's shapes
    styles.css      all styling, light and dark
    components/     one file per screen, plus Avatar and ZoneBars
docs/               vision, roadmap, architecture, deploy, risks
Dockerfile          one image for both processes
fly.toml            Fly.io settings
.github/workflows/  CI: tests, migrations on Postgres, web build
```

## Backend

### Starting up: `main.py`, `config.py`, `db.py`

`create_app(settings)` builds the whole API and puts the shared objects on `app.state`:

| `app.state.` | What it is |
|---|---|
| `settings` | Configuration (`Settings`) |
| `sessionmaker` | Opens database sessions |
| `hub` | `LiveHub`, the live rooms |
| `reminders` | `ReminderScheduler` |
| `mailer` | `Mailer`, which sends the sign-in codes |
| `code_requests` | `VisitorLimit`: how often one visitor may ask for a code |

Routes read from `app.state`, never from module globals, so each test gets its own app and database. There is no module-level `app`, which is why uvicorn runs with `--factory`.

- It refuses to start with the default JWT secret unless `dev_login` is on.
- `lifespan` starts the reminders with the API and stops them with it. They don't run with `dev_login` or without a bot token.
- When `Z2_WEB_DIST` is set, the API also serves the built web app at `/`, after the `/api` routes.
- `db.py` creates tables by itself on SQLite. On Postgres only migrations change the schema.

### Signing in: `auth/`, `api/auth.py`

There are no passwords. There are three ways in, and all end with our own token:

1. **Inside Telegram:** the SDK gives the web app `initData`, signed with the bot token.
2. **In a browser:** the Telegram Login Widget returns the user's details, also signed with the bot token, but with a different key.
3. **By email:** a six-digit code, see below.

For Telegram, `auth/telegram.py` recomputes the signature and rejects data older than 24 hours. `_upsert` then finds or creates the `User` by `telegram_id`, and `auth/tokens.py` issues our own token (JWT, valid for 7 days, or 30 after signing in by email). Every other request sends that token, and the `current_user` dependency turns it back into a `User`.

**Email codes** (`login_codes.py`, `emails.py`):

- `POST /auth/email/code` emails a code. The answer is the same whether or not the address has an account.
- `POST /auth/email/login` checks it. If the address is new, it answers `needs_name`, and the app sends the same code again with a name.
- A code lasts 10 minutes, works once and allows 5 tries. A new code replaces the old one. Only a keyed hash is stored, and rows older than a day are deleted when the next code is asked for.
- Limits: one code a minute and five an hour per address, ten an hour per visitor (in memory, so IP addresses are never stored), and 90 a day in total, just under Resend's free 100.
- Without an API key the routes return 404 and the app doesn't show the form. With `dev_login`, the email is printed in the API's output instead.

A Telegram account and an email account are separate users for now. Linking them isn't built.

`POST /auth/dev` signs in by name for local work. It returns 404 unless `dev_login` is on, and uses negative `telegram_id`s so it can't collide with a real person.

### Sessions: `api/meetings.py`

In code a session is a `Meeting`, and a person taking part is an `Attendance`. The host joins their own session automatically.

- **Who can see one** (`_can_see`): everyone for public sessions. For private ones, only the host, people who joined, and anyone with the invite code. Others get 404, so they can't tell it exists.
- **Over is over:** nobody new can join after the planned end, and a session that would already be over can't be created.
- **Voice link** (`_voice_link`): the host's own link if given, otherwise the community group for public sessions. Private sessions never fall back to the community group.
- **Leaving** before the start, or without having taken part, deletes the attendance, and with it the reminder. Otherwise it keeps their minutes and sets `left_at`. The app offers it before the start, to everyone but the host.

- **Cancelling** is for the host, before the start. It sets `cancelled_at` and keeps the row. Nobody can join or enter any more, and it disappears from the list except for people who joined, who see it marked as cancelled.

### Live rooms: `live.py`, `api/live.py`

`LiveHub` keeps rooms in memory: meeting → person → `LiveParticipant`. One person can have several sockets, for example a phone and a laptop.

Each reading is a heart rate or a talk-test answer. The time since the last reading is credited to the zone they were in **before** it, capped at 15 seconds, so a dropped connection doesn't earn minutes. Nothing is counted until 10 minutes before the session starts (`WARM_UP`): people who come earlier to try their sensor see their zone, but it doesn't affect their minutes, streak or average heart rate. Counting stops 30 minutes after the planned end (`OVERTIME`), for people who leave the app open. After every reading, everyone in the room gets the new state. A connection that doesn't take it within 2 seconds is skipped, so one bad network doesn't hold up the others.

When someone's **last** socket closes, `_persist` adds their totals to their `Attendance`. Raw readings are never saved. If the server stops hard mid-session, minutes not yet saved are lost.

### Zones: `zones.py`

Pure functions. `zone_profile` turns a birth year, resting and max heart rate into the lower limit of zones 1–5:

- Max heart rate, if unknown, is estimated as 208 − 0.7 × age (Tanaka).
- Zone limits are 50, 60, 70, 80 and 90% of heart-rate reserve, added to resting heart rate (Karvonen).
- A measured Zone 2 replaces the estimate, and the other zones move to stay in order.

`EFFORT_ZONES` maps talk-test answers to zones, for anyone without a sensor.

### Consent: `consent.py`

Heart rate is health data, so it is used only after an explicit yes to the current text (`HR_CONSENT_VERSION`). Two functions guard every read: `consented_profile` (zones without heart-rate numbers if there is no consent) and `shares_hr` (whether others may see BPM). Withdrawing deletes the stored heart-rate numbers and clears any live room. Zone 2 minutes stay.

### Reminders: `reminders.py`

`ReminderScheduler.run` is a loop inside the API process:

1. Find everyone due: the session starts within 15 minutes, they joined before that window, and `reminded_at` is empty.
2. For each person, set `reminded_at` first (the claim), then send. A restart therefore can't send it twice.
3. If Telegram was unreachable or asked us to slow down, undo the claim and try again in 30 seconds. If the person blocked the bot, or the send timed out, don't retry.
4. Sleep until 15 minutes before the next session. Creating a session calls `wake()`, because it may be the new earliest.

The same loop tells people that a session was cancelled. Cancelling calls `wake()`, and `cancel_told_at` is claimed like `reminded_at`. The host isn't told, and no reminder goes out for a cancelled session.

It sleeps instead of polling so that the Neon database can suspend when nobody uses it.

### Messages in the group: `recap.py`

Both need `Z2_GROUP_CHAT_ID`, and both are only about public sessions.

**Start message.** 15 minutes before the start, together with the reminders, the loop tells the group that the session is about to start. Its **Open session** button is also the way back into the app from the voice chat. A session created later than that is announced at once, until 10 minutes after its start. `Meeting.announced_at` is claimed before posting. Anyone who can host a public session can trigger one, so each host gets at most one in two hours (`HOST_GAP`), cancelled sessions included; their other sessions are simply not announced. If the host cancels after the message, the group isn't told: **Open session** then says that it was cancelled.

**Recap.**

10 minutes after the planned end, the same loop posts a recap. `Meeting.recap_at` is claimed before posting.

- It names people who took part for at least a minute, by first name. People who turned off `name_in_recap` are only counted.
- It shows the group's total Zone 2 minutes, never one person's. If only one person was in Zone 2, the total is left out, because it would be theirs. With fewer than two people taking part, nothing is posted.
- Minutes of people still in the room aren't saved yet, so they are read from `LiveHub.unsaved_totals`. If someone is saved while the recap is being built, even if they are already back in the room, it is tried again 30 seconds later.
- Titles and names are cleaned, so nobody can use the bot to post links or mentions.
- A recap more than 3 hours late, for example after an outage, is dropped.

### Streaks and the weekly message: `weekly.py`

A week counts if you took part in a session for at least a minute. The streak is the number of such weeks in a row. Weeks run Monday to Sunday in **UTC**, by the session's start time, because we don't store time zones.

- **In the app:** `GET /me/progress` returns your streak and this week so far. The session list shows it, only to you. Before this week's first session, it shows the streak that last week ended with.
- **On Telegram:** from Monday 08:00 UTC, the reminder loop sends each person who took part last week their sessions, Zone 2 minutes and streak. `User.week_told_at` is claimed before sending. People can turn it off (`weekly_message`). After an outage it is still sent until 20:00 UTC, then dropped.

### Sources: `sources.py`

Links can carry `src_<name>`, for example `?startapp=src_ig`. The web app sends the payload when signing in, and the server stores the name only when it creates the user. `python -m app.sources` prints totals per source. The links are in [deploy.md](deploy.md#which-channel-brings-people).

### Bot: `bot.py`

A separate process that polls Telegram. `/start` sends a welcome with a button that opens the app, and `/sessions` lists the next 10 public ones. In groups it uses a plain link, because Telegram rejects Mini App buttons there. While `Z2_OLD_TELEGRAM_BOT_TOKEN` is set, the same process also runs the retired bot, which only says "we've moved".

## Web app

`App.tsx` decides what is on screen, in this order:

1. Not signed in → `Login`
2. Not confirmed as 18 or older, safety check not done, or the consent text changed → `Onboarding`
3. Otherwise the current `View`: `list`, `create`, `profile`, `live` or `summary`

There is no router: a screen changes by calling `setView` (passed down as `go`).

| Screen | What it does |
|---|---|
| `Login` | Telegram Login Widget, the email code (`EmailLogin`), and the dev login if enabled |
| `Onboarding` | Confirming you're 18 or older, six safety questions, then the heart-rate choice. Answers stay on the device; only the outcome is sent |
| `MeetingList` | Upcoming sessions and your own; filter by topic, join or open one |
| `MeetingForm` | Host a session; shows invite links for a private one |
| `LiveMeeting` | Your zone, the talk test, the voice-chat button with how to come back, everyone else's zone, and `InviteButton` (Telegram's own menu around the app differs between iPhone and Android, so don't rely on it). Before the start, guests can leave and the host can cancel (`ExitSession`) |
| `Summary` | Your Zone 2 minutes and the group's total |
| `Profile` | Zones, heart-rate consent, retaking the safety check, the bot's chat, and signing out in a browser |

Three helpers do the difficult parts:

- **`telegram.ts`** is the only file that uses the Telegram SDK. Every function is safe to call in a normal browser. `allowReminders` asks for permission to message people who never pressed Start in the bot.
- **`useLive.ts`** keeps the live connection open. It re-sends the current reading every 3 seconds, because the server counts time between readings. It reconnects after 2 seconds, except when the server says you're not signed in, haven't joined, or the session was cancelled.
- **`heartRate.ts`** reads Bluetooth straps. It works in Chrome on desktop and Android, not on iPhone, so the talk test must always work.

In a browser the login token is kept in `localStorage`, so people stay signed in until they sign out or it expires. In Telegram the app signs in again by itself each time, and keeps the token in `sessionStorage`.

## What happens when…

**…someone opens a session link**

1. `t.me/RozomoveBot/app?startapp=m12_code` opens the web app in Telegram. In a browser the link is `/?start=m12_code`.
2. The app signs in, and `App.tsx` reads `m<id>[_<invite code>]`.
3. Someone new first confirms they're 18 or older and does the self-check.
4. Then the app calls `POST /meetings/12/join`, and they land in the live room.

**…someone hosts a session**

1. `MeetingForm` sends `POST /meetings`.
2. The API saves the meeting with the host already joined, then wakes the reminder scheduler.
3. 15 minutes before the start, everyone who joined early enough gets a Telegram message with an "Open session" button.

**…two people move together**

1. Each opens the session, and `useLive` connects the WebSocket with their token.
2. `api/live.py` checks the token and that they joined, then adds them to the room.
3. Every 3 seconds each app sends a heart rate or talk-test answer. The hub updates the zone and minutes and sends the room's state to everyone.
4. When they finish, the socket closes and their totals are saved. `Summary` waits half a second, then loads them.

**…someone turns heart rate off**

1. `PUT /me/hr-consent` with `granted: false` deletes their heart-rate numbers from `User` and `Attendance`.
2. `LiveHub.withdraw_hr` clears any live room, so others stop seeing their BPM at once.
3. `_persist` checks consent again when saving, so a late save can't bring the data back.

## Data model

One `User` hosts many `Meeting`s. An `Attendance` links one user to one meeting, at most once.

| Table | Fields |
|---|---|
| **User** | Identity: `telegram_id`, `email`, `display_name`, `username`, `photo_url`<br/>Zones: `birth_year`, `resting_hr`, `max_hr`, `zone2_low`, `zone2_high`, `share_bpm`<br/>Messages: `name_in_recap`, `weekly_message`, `week_told_at`<br/>Safety and consent: `safety_check_at`, `easy_mode`, `hr_consent_at`, `hr_consent_version`, `outdoor_notice_at`, `adult_confirmed_at`<br/>`source` (from the link at first sign-in), `created_at` |
| **LoginCode** | `email`, `code_hash`, `tries`, `used_at`, `created_at` |
| **Meeting** | `title`, `topic` (the host's own words), `category` (`fitness`, `triathlon`, `nutrition`, `politics`, `ai`, or null for any topic; to add one, change `Category` in `models.py` and `types.ts` and `CATEGORY_LABEL` in `zones.ts`), `host_id`, `starts_at`, `duration_min`, `activity` (`bike`, `treadmill`, `walk`, `run`, `any`), `visibility` (`public`, `private`), `invite_code` (private only), `voice_link`, `cancelled_at`, `announced_at`, `recap_at`, `created_at` |
| **Attendance** | `meeting_id`, `user_id`, `joined_at`, `left_at`, `reminded_at`, `cancel_told_at`, `samples` (heart-rate readings counted), `avg_hr`, `tracked_seconds`, `zone2_seconds` |

All times are stored as UTC without a time zone (`db.utcnow()`), because SQLite drops it. The API sends them with a `Z`, and the web app shows local time.

## HTTP API

Everything is under `/api`. All routes need the token except sign-in, `/health`, `/config` and `/public/sessions`. Local docs are at http://localhost:8000/docs.

| Route | Purpose |
|---|---|
| `POST /auth/telegram-webapp`, `/auth/telegram-login`, `/auth/dev` | Sign in; returns a token and the user |
| `POST /auth/email/code`, `/auth/email/login` | Email a sign-in code; sign in with it |
| `GET /me`, `PATCH /me` | Read or change your profile |
| `GET /me/progress` | Your streak and this week so far |
| `POST /me/adult` | Confirm you're 18 or older |
| `POST /me/safety-check` | Save the self-check outcome |
| `PUT /me/hr-consent` | Allow or withdraw heart-rate use |
| `POST /me/outdoor-notice` | Mark the outdoor notice as seen |
| `GET /meetings` (`?mine=true`), `POST /meetings` | List or create sessions |
| `GET /meetings/{id}` | One session |
| `POST /meetings/{id}/join`, `/leave` | Join or leave |
| `POST /meetings/{id}/cancel` | Cancel your own session before it starts |
| `GET /meetings/{id}/summary` | Your own minutes, who joined, and the group's total (null if it would be one other person's) |
| `WS /meetings/{id}/live?token=` | Live room, see below |
| `GET /public/sessions` | For rozomove.com: theme, time and number of sign-ups of public sessions in the next 14 days. No names and nothing a member wrote; at most 5 per host; kept in memory until a session or a sign-up changes, or for 30 minutes, so visitors don't keep the database awake |
| `GET /health`, `GET /config` | Health check; whether a community group, its recap and email sign-in are set up |

## Live protocol

`/api/meetings/{id}/live?token=<jwt>`

Client → server:
```json
{"type": "hr", "bpm": 132}
{"type": "effort", "level": "conversational"}
```
`level` is `easy`, `conversational`, `short_sentences` or `breathless`, for zones 1, 2, 3 and 4. BPM must be a whole number from 30 to 230.

Server → everyone in the room, after each change:
```json
{"type": "state", "participants": [
  {"user_id": 1, "name": "Ana", "zone": 2, "bpm": null, "zone2_pct": 87}
]}
```
`zone2_pct` is there only in your own entry, because others could work out your minutes from it.

Server → only the sender, if a message was refused: `{"type": "error", "detail": "..."}`.

Server → everyone in the room, if the host cancels: `{"type": "cancelled"}`. The web app then closes the connection.

The server closes the socket with **4401** (not signed in), **4403** (hasn't joined) or **4410** (cancelled). It accepts the connection first, because otherwise browsers hide the code.

## Rules that must hold

1. **Others see the zone, not BPM,** unless the person turned on `share_bpm`. Enforced in `LiveParticipant.public_state()` and `meeting_summary()`.
2. **No heart rate without consent.** New code that touches it uses `has_hr_consent`, `consented_profile` or `shares_hr`.
3. **Raw heart-rate readings are never saved,** and self-check answers never leave the device.
4. **Nobody sees another person's minutes.** The group recap and the session summary show totals, and only if at least two people were in Zone 2. If it was exactly two, each of them can still work out the other's minutes from the total. The live room sends `zone2_pct` only to the person it's about. `UserPublic` holds a name and nothing from Telegram.
5. **One machine per process.** Live rooms are in memory, and Telegram allows one poller per bot token.
6. **Nothing polls the database when idle.** An always-awake Neon runs past the free plan's compute hours.
7. **Never log the bot token, an email address or a sign-in code.** Telegram error messages and request URLs can contain the token.
8. **The previous release must work with a new migration,** because it is still running while the migration is applied.

## Tests

`cd backend && pytest`. Each test gets its own database, and nothing contacts Telegram.

| File | Covers |
|---|---|
| `test_public.py` | What the website shows about sessions, and what it must not |
| `test_meetings.py` | Sessions, invites, voice links, the live room and its privacy |
| `test_consent.py` | Consent, withdrawal, the safety check |
| `test_telegram_auth.py` | Telegram signatures and sign-in |
| `test_email_login.py` | Sign-in codes, their limits, and the email service's errors |
| `test_zones.py` | Zone maths |
| `test_reminders.py` | Who is reminded or told of a cancellation, retries, sleeping and waking |
| `test_recap.py` | The group's start message and recap: what they say, when they are posted, and privacy |
| `test_weekly.py` | Streaks, and who gets the Monday message and when |
| `test_sources.py` | `src_` links and the report |
| `test_bot.py` | Bot replies and buttons |
| `test_deploy.py` | Migrations match the models; serving the web app |

The web app has no automated tests, only `npm run typecheck`. CI also runs the migrations on a real Postgres.

## Making a change

| To… | Change |
|---|---|
| Add a database field | `models.py`, then a migration ([deploy.md](deploy.md#schema-changes)). `test_migrations_match_models` fails without one |
| Return it from the API | `schemas.py` and `web/src/types.ts` |
| Add a route | A file in `api/`, then a method in `web/src/api.ts` |
| Add a screen | A component, plus an entry in the `View` type in `App.tsx` |
| Add a setting | `config.py`, `backend/.env.example`, and `fly.toml` or a Fly secret |
| Change the consent text | `consentText.ts`; if its meaning changes, also `HR_CONSENT_VERSION` in `consent.py` |
| Let sessions be moved or rescheduled | Also call `app.state.reminders.wake` and clear `reminded_at` |

## Known gaps

- A session can't be edited after it's created. A host can cancel it before the start, not after.
- Someone with both a Telegram and an email account has two separate users.
- People without Telegram get no reminders or cancellation messages, and can't hear a session whose voice chat is on Telegram. The list says where the voice is.
- Python packages aren't pinned to exact versions, so each deploy installs the newest ones that fit.
- Someone who quits onboarding after the safety questions isn't asked about heart rate again. They can turn it on in their profile.
- Data export and account deletion aren't built.

## Scaling path (only when needed)

Postgres and Alembic migrations are in place. Next: Redis pub/sub for `LiveHub`, then LiveKit audio for standalone, then the native companion app.
