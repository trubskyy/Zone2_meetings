# Risks and safety

## Physical safety

- **Outdoor cycling and running:** audio only. The live view must never require looking at the screen. Show a one-time safety notice before the first outdoor session: stay aware of traffic, keep one ear free or use bone-conduction headphones, and follow local laws.
- **Medical:** this isn't a medical device and gives no medical advice. Zones are estimates.
- **Safety self-check (built):** six yes/no questions at first sign-in, in our own words after the ACSM 2018 pre-participation logic. Any "yes" sets *easy mode*: walking and the talk test by default, coaching that doesn't push, and advice to check with a doctor before exercising harder than an easy walk. It never blocks a session and never claims to diagnose. Answers stay on the device; only the outcome is stored. It can be retaken from the profile.
- **Outdoor notice (built):** shown once before the first walk, run or ride (not treadmill).
- **Heart-rate spikes:** we may *suggest* easing off ("you've been above Zone 2 for 5 min"). We don't diagnose, and we don't promise emergency detection.

## Privacy and health data

- Heart rate is **special-category health data under GDPR**. Collect it only with explicit opt-in consent, explain why, and let users export and delete it. **Built:** versioned opt-in consent, enforced on the server (live BPM dropped and heart-rate profile fields refused without it), and withdrawal that erases the stored heart-rate numbers. **Not built yet:** data export and account deletion.
- **Zone, not BPM**, is shared by default (`share_bpm = false`).
- **Teams:** employers see aggregate data only, never individual heart rate or attendance used for performance purposes. Put this in the Teams contract.
- Keep raw heart-rate samples only as long as needed. Today we store per-session aggregates only.
- **Group recap (built):** after a public session, the Telegram group sees first names and the group's total Zone 2 minutes, never one person's minutes and nothing about heart rate. There is no total if only one person was in Zone 2, and no recap if only one took part. The session screen says so beforehand, and people can hide their name in their profile.
- **Weekly message (built):** on Mondays the bot privately sends each person their own sessions, Zone 2 minutes and streak, so those numbers pass through Telegram. Nothing about heart rate, and it can be turned off in the profile. Only you see your streak.
- **Email address (built, off until switched on):** used only to sign in. Others never see it. The code goes through Resend, which stores message content in the US. We keep only a keyed hash of each code, delete old ones, and never store IP addresses.
- **Session summary (built):** you see your own minutes and the group's total, never another person's minutes.
- **Channel of origin (built):** we store which link brought someone (`source`, such as "ig") at first sign-in. Reports show totals only. There are no ad or analytics pixels.
- HIPAA generally applies to covered entities (healthcare providers and plans) and their business associates. Check this again if we ever sell to health plans or clinics.

## Product and market

| Risk | Mitigation |
|---|---|
| People won't switch meeting tools (Spot's lesson) | Lead with community sessions. For teams, be a companion to their existing meeting tool. |
| Novelty fades after week 2 | Rituals (fixed weekly slots), hosts, streaks. Measure week-4 retention first. |
| Telegram's audience doesn't fit Western companies | Standalone web app with the Login Widget; email sign-in is built. |
| Talking during exercise is harder than expected for unfit people | Zone 2 for a beginner is slow. Encourage walking or easy spinning, and make "easy" a valid choice. |

## Technical

| Risk | Mitigation |
|---|---|
| No Web Bluetooth in iOS web views (including Telegram) | Self-reported effort works everywhere. A native companion comes in phase 3. |
| Telegram Bot API limits (bots can't run voice chats) | Use native voice-chat links. Our own audio only in standalone. |
| Microphone and WebRTC inside the Telegram web view | Test early in phase 0. |
| Single-process `LiveHub` | Fine for the beta. Redis pub/sub when we scale beyond one instance. |
| Telegram platform policy changes (payments in Stars, Mini App rules) | Keep the standalone surface viable. Watch the Bot API changelog. |
