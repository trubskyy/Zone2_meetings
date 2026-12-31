"""Telegram bot: the front door to the Mini App.

Run with `python -m app.bot`. It reads the same DB as the API (Z2_DATABASE_URL).
Telegram requires the Mini App URL (Z2_WEB_APP_URL) to be HTTPS — use a tunnel in development.
"""

import asyncio
import logging
import signal
from datetime import timedelta

from sqlalchemy import select
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonCommands,
    MenuButtonWebApp,
    Update,
    WebAppInfo,
)
from telegram.constants import ChatType
from telegram.error import InvalidToken, TelegramError
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from app.config import get_settings
from app.db import make_sessionmaker, utcnow
from app.links import app_link
from app.models import MAX_DURATION_MIN, Meeting, Visibility
from app.sources import source_from_start

log = logging.getLogger(__name__)

# Copy comes from content/telegram-copy.md in the company repo.
CHANNEL = "t.me/rozomove"
ABOUT = "A community of Zone 2 movers. Move easy, talk, together. Not a medical device."
DESCRIPTION = (
    "Take the calls you'd take anyway on the move, at a talk-test pace, with people who train the same way. "
    f"Open the app to see your zone in a live session. Updates: {CHANNEL}"
)
COMMANDS = [("start", "Open Rozomove"), ("sessions", "Upcoming sessions")]


def welcome(group_url: str = "") -> str:
    group = f"• Sessions and chat: {group_url}\n" if group_url else ""
    return (
        "Hi, welcome to Rozomove, a community of Zone 2 movers.\n\n"
        "• Open the app to set up your zones and join a session (button below)\n"
        f"{group}"
        f"• Updates: {CHANNEL}\n\n"
        "No heart-rate strap? The talk test works: if you can talk in full sentences but couldn't sing, "
        "you're probably at an easy pace.\n"
        "Not a medical device."
    )


def build_application() -> Application:
    settings = get_settings()
    if not settings.telegram_bot_token:
        raise SystemExit("Set Z2_TELEGRAM_BOT_TOKEN to run the bot.")
    sessionmaker = make_sessionmaker(settings.database_url)

    def open_button(
        update: Update, context: ContextTypes.DEFAULT_TYPE, text: str, source: str | None = None
    ) -> InlineKeyboardMarkup:
        # Telegram rejects the whole message if a web_app button is sent outside a private chat.
        if update.effective_chat.type == ChatType.PRIVATE:
            url = settings.web_app_url
            if source:  # t.me/<bot>?start=src_ig: hand it on, so the app can record it at sign-in
                url = f"{url.rstrip('/')}/?start=src_{source}"
            button = InlineKeyboardButton(text, web_app=WebAppInfo(url=url))
        else:
            button = InlineKeyboardButton(text, url=app_link(context.bot.username, settings.telegram_app_short_name))
        return InlineKeyboardMarkup([[button]])

    async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        source = source_from_start(context.args[0]) if context.args else None
        await update.effective_message.reply_text(
            welcome(settings.group_url), reply_markup=open_button(update, context, "Open Rozomove", source)
        )

    def upcoming() -> list[Meeting]:
        """The next public sessions, and those still running, as in the app's list."""
        now = utcnow()
        with sessionmaker() as db:
            found = db.scalars(
                select(Meeting)
                .where(
                    Meeting.visibility == Visibility.public,
                    Meeting.cancelled_at.is_(None),
                    Meeting.starts_at >= now - timedelta(minutes=MAX_DURATION_MIN),
                )
                .order_by(Meeting.starts_at)
            )
            return [m for m in found if m.ends_at > now][:10]

    async def sessions(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        # In a thread: waking a suspended database takes a moment, and the bot should keep answering others.
        found = await asyncio.to_thread(upcoming)
        lines = [f"• {m.starts_at:%a %d %b %H:%M} UTC: {m.title} ({m.activity.value})" for m in found]
        text = "Upcoming sessions:\n" + "\n".join(lines) if lines else "No sessions scheduled yet. Host one!"
        await update.effective_message.reply_text(text, reply_markup=open_button(update, context, "Join or host"))

    async def chat_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        # For setting up Z2_GROUP_CHAT_ID; not in COMMANDS because members don't need it.
        await update.effective_message.reply_text(f"This chat's ID: {update.effective_chat.id}")

    async def post_init(app: Application) -> None:
        # The persistent button next to the chat input.
        await app.bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="Open Rozomove", web_app=WebAppInfo(url=settings.web_app_url))
        )
        try:
            await app.bot.set_my_short_description(ABOUT)
            await app.bot.set_my_description(DESCRIPTION)
            await app.bot.set_my_commands(COMMANDS)
        except TelegramError as e:  # profile texts are cosmetic; never keep the bot down for them
            log.warning("Could not update the bot's profile: %s", type(e).__name__)

    application = Application.builder().token(settings.telegram_bot_token).post_init(post_init).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("sessions", sessions))
    application.add_handler(CommandHandler("chatid", chat_id))
    return application


def build_moved_application(old_token: str, current_username: str) -> Application:
    """The retired bot: answers everything with where to find the current one."""
    text = f"We've moved. Rozomove now lives at @{current_username}. Your account comes with you."

    async def moved(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(text)

    async def post_init(app: Application) -> None:
        # Its app button would open a Mini App signed with the old token, which the API now rejects.
        await app.bot.set_chat_menu_button(menu_button=MenuButtonCommands())

    application = Application.builder().token(old_token).post_init(post_init).build()
    application.add_handler(MessageHandler(filters.ChatType.PRIVATE, moved))
    return application


async def _start(application: Application) -> None:
    await application.initialize()
    await application.post_init(application)
    await application.start()
    await application.updater.start_polling()


async def _stop(application: Application) -> None:
    if application.updater.running:
        await application.updater.stop()
    if application.running:
        await application.stop()
    await application.shutdown()


async def run() -> None:
    settings = get_settings()
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)

    running = [build_application()]
    try:
        try:
            await _start(running[0])
        except InvalidToken:
            # Not the error itself: its text holds the token.
            raise SystemExit("Telegram rejected Z2_TELEGRAM_BOT_TOKEN.") from None
        if settings.old_telegram_bot_token and settings.old_telegram_bot_token != settings.telegram_bot_token:
            old = build_moved_application(settings.old_telegram_bot_token, running[0].bot.username)
            running.append(old)
            try:
                await _start(old)
            except TelegramError as e:  # e.g. the token was revoked; the current bot must keep running
                log.warning("Retired bot not started: %s", type(e).__name__)  # its text can hold the token
        log.info("Bot started")
        await stop.wait()
    finally:
        for application in reversed(running):
            await _stop(application)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    # httpx logs full request URLs at INFO, and Telegram URLs contain the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(run())


if __name__ == "__main__":
    main()
