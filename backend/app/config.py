from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. Every field can be set via an env var prefixed with Z2_."""

    model_config = SettingsConfigDict(env_prefix="Z2_", env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./zone2.db"
    telegram_bot_token: str = ""
    jwt_secret: str = "change-me"
    jwt_ttl_hours: int = 24 * 7
    # Longer after signing in by email, where a new sign-in means waiting for a new code.
    email_jwt_ttl_hours: int = 24 * 30
    # Max age of Telegram initData / Login Widget payloads we accept.
    telegram_auth_max_age_s: int = 24 * 3600
    # API key of the email service (Resend). Empty: no sign-in by email.
    resend_api_key: str = ""
    # Must be on a domain verified at Resend.
    email_from: str = "Rozomove <hello@rozomove.com>"
    # Sign-in emails per UTC day. Resend's free plan stops at 100.
    email_daily_limit: int = 90
    # Enables POST /api/auth/dev for local development without Telegram. Never enable in production.
    dev_login: bool = False
    # Token of a retired bot. While set, the bot process also answers there, pointing people to the current bot.
    old_telegram_bot_token: str = ""
    # Link to the community's Telegram group: in the /start reply, and the default voice chat of public sessions.
    # A public group can use https://t.me/<name>?videochat, which opens its voice chat directly.
    group_url: str = ""
    # Numeric id of that group, for the recap after a public session; send /chatid there to see it. 0: no recaps.
    group_chat_id: int = 0
    # Mini App short name from BotFather (/newapp). The bot links to t.me/<bot>/<name> in groups.
    telegram_app_short_name: str = ""
    web_app_url: str = "http://localhost:5173"
    cors_origins: list[str] = ["http://localhost:5173"]
    # Directory with the built web app. When set, the API also serves it at / (single-origin production).
    web_dist: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
