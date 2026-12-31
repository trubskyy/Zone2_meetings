"""Links into Telegram."""


def app_link(bot_username: str, short_name: str) -> str:
    """Opens the Mini App from any chat; without a short name, opens the private chat with the bot."""
    return f"https://t.me/{bot_username}/{short_name}" if short_name else f"https://t.me/{bot_username}"


def session_link(bot_username: str, short_name: str, meeting_id: int) -> str:
    """Opens one public session, with the same payload as the app's invite links."""
    link = app_link(bot_username, short_name)
    return f"{link}?startapp=m{meeting_id}" if short_name else link
