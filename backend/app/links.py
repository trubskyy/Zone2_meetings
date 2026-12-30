"""Links into Telegram."""


def app_link(bot_username: str, short_name: str) -> str:
    """Opens the Mini App from any chat; without a short name, opens the private chat with the bot."""
    return f"https://t.me/{bot_username}/{short_name}" if short_name else f"https://t.me/{bot_username}"
