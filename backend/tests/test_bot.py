"""Bot texts and the retired bot. Nothing here talks to Telegram."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.error import InvalidToken

from app import bot
from app.config import Settings
from app.db import make_sessionmaker, utcnow
from app.models import Meeting, User


def test_profile_texts_fit_telegram_limits():
    assert len(bot.ABOUT) <= 120
    assert len(bot.DESCRIPTION) <= 512
    assert "Not a medical device" in bot.ABOUT


def test_welcome_mentions_the_group_only_when_set():
    assert "Sessions and chat" not in bot.welcome()
    assert "Sessions and chat: https://t.me/+abc" in bot.welcome("https://t.me/+abc")
    assert "t.me/rozomove" in bot.welcome() and "Not a medical device" in bot.welcome()


def test_retired_bot_points_to_the_current_one():
    app = bot.build_moved_application("1:old", "RozomoveBot")
    message = SimpleNamespace(reply_text=AsyncMock())
    [handler] = app.handlers[0]
    asyncio.run(handler.callback(SimpleNamespace(effective_message=message), None))
    assert "@RozomoveBot" in message.reply_text.call_args.args[0]


@pytest.mark.parametrize("old_token, expected", [("", ["new"]), ("1:new", ["new"]), ("1:old", ["new", "old"])])
def test_a_broken_retired_bot_does_not_stop_the_current_one(monkeypatch, caplog, old_token, expected):
    new, old = SimpleNamespace(name="new", bot=SimpleNamespace(username="RozomoveBot")), SimpleNamespace(name="old")
    started, stopped = [], []

    async def start(app):
        started.append(app.name)
        if app is old:
            raise InvalidToken("The token `1:old` was rejected by the server.")  # what the library says

    async def stop(app):
        stopped.append(app.name)

    class StopAtOnce(asyncio.Event):
        async def wait(self):
            return True

    settings = Settings(_env_file=None, telegram_bot_token="1:new", old_telegram_bot_token=old_token)
    monkeypatch.setattr(bot, "get_settings", lambda: settings)
    monkeypatch.setattr(bot, "build_application", lambda: new)
    monkeypatch.setattr(bot, "build_moved_application", lambda token, username: old)
    monkeypatch.setattr(bot, "_start", start)
    monkeypatch.setattr(bot, "_stop", stop)
    monkeypatch.setattr(bot.asyncio, "Event", StopAtOnce)
    asyncio.run(bot.run())
    assert started == expected and stopped == expected[::-1]
    assert "1:old" not in caplog.text


def test_a_rejected_token_is_not_printed(monkeypatch):
    async def start(app):
        raise InvalidToken("The token `1:new` was rejected by the server.")

    monkeypatch.setattr(bot, "get_settings", lambda: Settings(_env_file=None, telegram_bot_token="1:new"))
    monkeypatch.setattr(bot, "build_application", lambda: None)
    monkeypatch.setattr(bot, "_start", start)
    monkeypatch.setattr(bot, "_stop", AsyncMock())
    with pytest.raises(SystemExit) as stopped:
        asyncio.run(bot.run())
    assert "1:new" not in str(stopped.value) and stopped.value.__suppress_context__


@pytest.mark.parametrize("command", ["start", "sessions"])
@pytest.mark.parametrize(
    "chat_type, short_name, expected",
    [
        ("private", "app", "https://app.example"),
        ("group", "app", "https://t.me/RozomoveBot/app"),
        ("supergroup", "app", "https://t.me/RozomoveBot/app"),
        ("supergroup", "", "https://t.me/RozomoveBot"),
    ],
)
def test_app_button_fits_the_chat(monkeypatch, tmp_path, command, chat_type, short_name, expected):
    """Telegram refuses web_app buttons outside private chats, so groups get a plain link."""
    settings = Settings(
        _env_file=None,
        telegram_bot_token="1:new",
        telegram_app_short_name=short_name,
        web_app_url="https://app.example",
        database_url=f"sqlite:///{tmp_path}/bot.db",
    )
    monkeypatch.setattr(bot, "get_settings", lambda: settings)
    app = bot.build_application()
    [handler] = [h for h in app.handlers[0] if command in h.commands]
    message = SimpleNamespace(reply_text=AsyncMock())
    update = SimpleNamespace(effective_message=message, effective_chat=SimpleNamespace(type=chat_type))
    asyncio.run(handler.callback(update, SimpleNamespace(bot=SimpleNamespace(username="RozomoveBot"), args=[])))
    [[button]] = message.reply_text.call_args.kwargs["reply_markup"].inline_keyboard
    if chat_type == "private":
        assert button.web_app.url == expected and button.url is None
    else:
        assert button.url == expected and button.web_app is None


@pytest.mark.parametrize("payload, query", [("src_ig", "/?start=src_ig"), ("nonsense", "")])
def test_start_hands_the_source_to_the_app(monkeypatch, tmp_path, payload, query):
    settings = Settings(
        _env_file=None,
        telegram_bot_token="1:new",
        web_app_url="https://app.example",
        database_url=f"sqlite:///{tmp_path}/bot.db",
    )
    monkeypatch.setattr(bot, "get_settings", lambda: settings)
    [handler] = [h for h in bot.build_application().handlers[0] if "start" in h.commands]
    message = SimpleNamespace(reply_text=AsyncMock())
    update = SimpleNamespace(effective_message=message, effective_chat=SimpleNamespace(type="private"))
    asyncio.run(handler.callback(update, SimpleNamespace(args=[payload])))
    [[button]] = message.reply_text.call_args.kwargs["reply_markup"].inline_keyboard
    assert button.web_app.url == "https://app.example" + query


def test_sessions_leaves_out_cancelled_and_finished_ones(monkeypatch, tmp_path):
    url = f"sqlite:///{tmp_path}/bot.db"
    with make_sessionmaker(url)() as db:
        host, soon = User(telegram_id=1, display_name="Ana"), utcnow() + timedelta(hours=1)
        db.add(Meeting(title="Easy Hour", host=host, starts_at=soon))
        db.add(Meeting(title="Coffee Ride", host=host, starts_at=soon, cancelled_at=utcnow()))
        db.add(Meeting(title="Still on", host=host, starts_at=utcnow() - timedelta(minutes=80), duration_min=90))
        db.add(Meeting(title="Over", host=host, starts_at=utcnow() - timedelta(minutes=20), duration_min=10))
        db.commit()
    settings = Settings(_env_file=None, telegram_bot_token="1:new", database_url=url)
    monkeypatch.setattr(bot, "get_settings", lambda: settings)
    [handler] = [h for h in bot.build_application().handlers[0] if "sessions" in h.commands]
    message = SimpleNamespace(reply_text=AsyncMock())
    update = SimpleNamespace(effective_message=message, effective_chat=SimpleNamespace(type="private"))
    asyncio.run(handler.callback(update, None))
    text = message.reply_text.call_args.args[0]
    assert "Easy Hour" in text and "Still on" in text
    assert "Coffee Ride" not in text and "Over" not in text


def test_chatid_shows_the_groups_id(monkeypatch, tmp_path):
    settings = Settings(_env_file=None, telegram_bot_token="1:new", database_url=f"sqlite:///{tmp_path}/bot.db")
    monkeypatch.setattr(bot, "get_settings", lambda: settings)
    [handler] = [h for h in bot.build_application().handlers[0] if "chatid" in h.commands]
    message = SimpleNamespace(reply_text=AsyncMock())
    asyncio.run(handler.callback(SimpleNamespace(effective_message=message, effective_chat=SimpleNamespace(id=-1007)), None))
    assert "-1007" in message.reply_text.call_args.args[0]
