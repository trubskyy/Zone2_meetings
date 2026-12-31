# Roadmap

Each phase has an exit test. Move on when the test passes, not when a date arrives.

## Phase 0: Concierge MVP (weeks 1–8, almost no code)

Run **Zone 2 Club** by hand. See the community playbook in the company repo ([`content/community-playbook.md`](https://github.com/trubskyy/zone2-company/blob/main/content/community-playbook.md)).

- A Telegram channel for announcements, plus one group per regular session. Audio uses Telegram's native voice chat.
- A Strava club for activity recaps.
- 5–10 themed sessions per week. Indoor bike first, then walk and run.
- A post-session form: zone self-report, enjoyment, "would you come again?"
- **Technical test in parallel:** confirm microphone access and WebRTC audio inside the Telegram web view on iOS and Android. This decides whether standalone-style audio can ever run inside the Mini App.

**Exit test:** at least 30% of first-time attendees attend again in week 4, and at least 3 hosts run sessions without being asked.

## Phase 1: Mini App beta (this repo's first code)

- [x] Backend skeleton: Telegram auth, profiles, personal zones, meetings, join/leave
- [x] Live zone room over WebSocket (heart rate or self-reported effort)
- [x] Web app: meeting list, create, live view, profile, Web Bluetooth heart rate
- [x] Bot: `/start` opens the Mini App, `/sessions` lists upcoming sessions
- [x] Deploy: Fly.io with Neon Postgres, Fly app `zone2-club`
- [x] Alembic migrations and CI (tests, migrations on Postgres, web build; optional deploy from `main`), see [deploy.md](deploy.md)
- [x] "I'm 18 or older" before the self-check (only the date is stored), and no birth year under 18. Earlier members are asked once
- [x] Safety self-check at first sign-in (easy mode on any "yes"), explicit heart-rate consent with withdrawal and erasure, one-time outdoor notice, "zones are estimates" copy
- [x] Move to `app.rozomove.com` and `@RozomoveBot`: certificate, settings, BotFather domain and Mini App, Rozomove naming, `noindex`
- [ ] Test on a real iPhone and Android: sign-in, `?startapp=` link, live zone, talk test, and whether a Telegram voice chat keeps running while the Mini App is open
- [ ] A week after the move: redirect `zone2-club.fly.dev` to `app.rozomove.com`, drop it from CORS, retire `@Qplaxf_bot`
- [x] Bot reminders 15 min before a session you joined (still to check on a real phone)
- [x] Leave a session before it starts, which also cancels its reminder
- [x] Cancel a session you host: everyone who joined is told on Telegram
- [x] Join attribution: a link's `src_<name>` is stored at first sign-in, see [deploy.md](deploy.md)
- [x] Streaks (weeks in a row with a session) and a private weekly "Zone 2 minutes" message on Mondays (still to check on a real phone)
- [x] Message in the group 15 minutes before a public session, with a button into it (needs `Z2_GROUP_CHAT_ID`; still to check on a real phone)
- [x] Session recap in the group: who took part, total Zone 2 minutes (needs `Z2_GROUP_CHAT_ID`, see [deploy.md](deploy.md))
- [ ] Sign in by email with a six-digit code: built, off until `Z2_RESEND_API_KEY` is set, see [deploy.md](deploy.md)
- [ ] Link a Telegram and an email account; delete my account
- [ ] Reminders and cancellations by email, for people without Telegram

**Exit test:** at least 50% of concierge regulars switch to the Mini App, and week-4 retention doesn't fall.

## Phase 2: Standalone and Pro

- Standalone audio with LiveKit
- Strava/Garmin import for after-session recaps
- Opt-in transcription and AI notes (Pro)
- Telegram Stars and Stripe payments; host-paid sessions

**Exit test:** 2–5% of active members pay.

## Phase 3: Native companion and Teams

- React Native companion: Bluetooth heart-rate straps on iOS, Apple Watch / HealthKit, Wear OS
- Bluetooth fitness-machine data (speed and power from trainers and treadmills)
- Teams: shared calendar, aggregate reporting, Zoom/Meet/Teams companion mode

## Parked (revisit only with evidence)

AR glasses overlays, live location maps, emergency beacons, athlete appearances, podcast library.
