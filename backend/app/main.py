import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api import auth, live, meetings, public, users
from app.config import Settings, get_settings
from app.db import make_sessionmaker
from app.emails import Mailer
from app.live import LiveHub
from app.login_codes import VisitorLimit
from app.reminders import ReminderScheduler


class WebApp(StaticFiles):
    """The built web app. Vite hashes names under assets/, so only those are safe to cache for long."""

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        hashed = path.startswith("assets/")
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if hashed else "no-cache"
        # Out of search engines until the founder decides otherwise (company repo, brain/decisions.md).
        response.headers["X-Robots-Tag"] = "noindex"
        return response


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: Settings = app.state.settings
    # Not with dev_login: a local or test server must never message real people.
    if not settings.telegram_bot_token or settings.dev_login:
        yield
        return
    task = asyncio.create_task(app.state.reminders.run())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    if settings.jwt_secret == "change-me" and not settings.dev_login:
        raise RuntimeError("Set Z2_JWT_SECRET before running without Z2_DEV_LOGIN.")
    app = FastAPI(title="Zone 2 Meeting API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.sessionmaker = make_sessionmaker(settings.database_url)
    app.state.hub = LiveHub()
    app.state.upcoming = public.UpcomingCache()
    app.state.mailer = Mailer(settings.resend_api_key, settings.email_from, dev=settings.dev_login)
    app.state.code_requests = VisitorLimit()
    app.state.reminders = ReminderScheduler(
        app.state.sessionmaker,
        settings.telegram_bot_token,
        settings.web_app_url,
        group_chat_id=settings.group_chat_id,
        group_url=settings.group_url,
        app_short_name=settings.telegram_app_short_name,
        unsaved_totals=app.state.hub.unsaved_totals,
        weekly_messages=True,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    api = APIRouter(prefix="/api")

    @api.get("/health")
    def health():
        return {"ok": True}

    @api.get("/config")
    def config():
        # What the web app needs to know about this deployment. Public, so no links or secrets.
        return {
            "community_group": bool(settings.group_url),
            "group_recap": bool(settings.group_chat_id),
            "email_login": app.state.mailer.enabled,
        }

    for module in (auth, users, meetings, public, live):
        api.include_router(module.router)
    app.include_router(api)
    if settings.web_dist:
        # Mounted last so /api routes win.
        app.mount("/", WebApp(directory=settings.web_dist, html=True), name="web")
    return app

