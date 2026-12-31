import zlib

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.users import user_out
from app.auth.telegram import TelegramAuthError, TelegramIdentity, verify_login_widget, verify_webapp_init_data
from app.auth.tokens import get_settings_dep, issue_token
from app.config import Settings
from app.db import get_db, utcnow
from app.emails import EmailError
from app.login_codes import (
    TTL,
    TooManyCodes,
    check_code,
    create_code,
    discard_code,
    give_back_try,
    use_code,
)
from app.models import User
from app.schemas import DevAuthIn, EmailCodeIn, EmailLoginIn, EmailLoginOut, LoginWidgetAuthIn, TokenOut, WebAppAuthIn
from app.sources import source_from_start

router = APIRouter(prefix="/auth", tags=["auth"])


def _upsert(db: Session, ident: TelegramIdentity, start: str | None) -> User:
    find = select(User).where(User.telegram_id == ident.telegram_id)
    user = db.scalar(find)
    if user is None:
        # Cut to fit the column: Telegram allows a first and a last name of 64 characters each, plus our space.
        name = ident.display_name[:128]
        user = User(telegram_id=ident.telegram_id, display_name=name, source=source_from_start(start))
        db.add(user)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()  # the app was opened twice at once, and the other one was first
            user = db.scalars(find).one()
    # Keep Telegram-sourced fields fresh; display_name is user-editable after creation.
    user.username = ident.username
    user.photo_url = ident.photo_url if len(ident.photo_url or "") <= 512 else None
    db.commit()
    return user


def _token_response(user: User, settings: Settings) -> TokenOut:
    return TokenOut(token=issue_token(user.id, settings), user=user_out(user))


@router.post("/telegram-webapp", response_model=TokenOut)
def telegram_webapp(body: WebAppAuthIn, db: Session = Depends(get_db), settings: Settings = Depends(get_settings_dep)):
    try:
        ident = verify_webapp_init_data(body.init_data, settings.telegram_bot_token, settings.telegram_auth_max_age_s)
    except TelegramAuthError as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(e)) from e
    return _token_response(_upsert(db, ident, body.start), settings)


@router.post("/telegram-login", response_model=TokenOut)
def telegram_login(body: LoginWidgetAuthIn, db: Session = Depends(get_db), settings: Settings = Depends(get_settings_dep)):
    try:
        ident = verify_login_widget(
            body.model_dump(exclude={"start"}),  # ours, so not part of what Telegram signed
            settings.telegram_bot_token,
            settings.telegram_auth_max_age_s,
        )
    except TelegramAuthError as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(e)) from e
    return _token_response(_upsert(db, ident, body.start), settings)


@router.post("/dev", response_model=TokenOut)
def dev_login(body: DevAuthIn, db: Session = Depends(get_db), settings: Settings = Depends(get_settings_dep)):
    if not settings.dev_login:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    # Negative ids can never collide with real Telegram users.
    telegram_id = body.telegram_id or -zlib.crc32(body.name.encode())
    ident = TelegramIdentity(telegram_id=telegram_id, first_name=body.name)
    return _token_response(_upsert(db, ident, body.start), settings)


def _visitor_ip(request: Request) -> str:
    # Fly's proxy sets this header itself, so a visitor can't make it up. Without the proxy, use the connection.
    return request.headers.get("Fly-Client-IP") or (request.client.host if request.client else "")


@router.post("/email/code", status_code=status.HTTP_204_NO_CONTENT)
def email_code(
    body: EmailCodeIn, request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings_dep)
):
    """Email a sign-in code. The answer is the same whether or not the address has an account."""
    mailer = request.app.state.mailer
    if not mailer.enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if not request.app.state.code_requests.allow(_visitor_ip(request)):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "That's a lot of codes. Please try again in an hour.")
    try:
        code_id, code = create_code(db, body.email, settings.jwt_secret, utcnow(), settings.email_daily_limit)
    except TooManyCodes as e:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(e)) from e
    minutes = int(TTL.total_seconds() // 60)
    try:
        mailer.send(
            body.email,
            f"{code} is your Rozomove code",
            f"Your Rozomove sign-in code is {code}\n\n"
            f"It works once, for {minutes} minutes. Never share it with anyone.\n\n"
            "If you didn't ask for it, you can ignore this email.",
        )
    except EmailError as e:
        discard_code(db, code_id)
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "We couldn't send the email. Check the address, or try again later."
        ) from e


@router.post("/email/login", response_model=EmailLoginOut)
def email_login(
    body: EmailLoginIn, request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings_dep)
):
    if not request.app.state.mailer.enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    now = utcnow()
    code_id = check_code(db, body.email, body.code, settings.jwt_secret, now)
    if code_id is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "That code is wrong or has expired. Check it, or ask for a new one."
        )
    user = db.scalar(select(User).where(User.email == body.email))
    if user is None and body.name is None:
        give_back_try(db, code_id)
        return EmailLoginOut(needs_name=True)
    if not use_code(db, code_id, now):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That code was already used. Ask for a new one.")
    if user is None:
        user = User(email=body.email, display_name=body.name, source=source_from_start(body.start))
        db.add(user)
    db.commit()
    token = issue_token(user.id, settings, settings.email_jwt_ttl_hours)
    return EmailLoginOut(token=token, user=user_out(user))
