"""Signing in by email. Nothing here sends a real email."""

import re
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.emails import EmailError, Mailer
from app.login_codes import VisitorLimit, normalize_email
from app.main import create_app
from app.models import LoginCode, User


class FakeMailer:
    enabled = True

    def __init__(self):
        self.sent = []
        self.fails = False

    def send(self, to, subject, text):
        if self.fails:
            raise EmailError
        self.sent.append((to, subject, text))

    def last_code(self):
        return re.search(r"\d{6}", self.sent[-1][2])[0]


@pytest.fixture
def mailer(client):
    client.app.state.mailer = FakeMailer()
    return client.app.state.mailer


@pytest.fixture
def ask(client, mailer):
    """ask("ana@example.com") -> the code we emailed. Earlier codes are aged, so the cooldown doesn't get in the way."""

    def _ask(email="ana@example.com"):
        age(client, timedelta(minutes=2))
        r = client.post("/api/auth/email/code", json={"email": email})
        assert r.status_code == 204, r.text
        return mailer.last_code()

    return _ask


def age(client, by):
    with client.app.state.sessionmaker() as db:
        for row in db.scalars(select(LoginCode)):
            row.created_at -= by
        db.commit()


def log_in(client, code, email="ana@example.com", **kw):
    return client.post("/api/auth/email/login", json={"email": email, "code": code, **kw})


def wrong(code):
    return f"{(int(code) + 1) % 10**6:06}"


def test_sign_up_then_sign_in(client, ask, mailer):
    code = ask(" Ana@Example.com ")
    assert mailer.sent[-1][0] == "ana@example.com"
    first = log_in(client, code, start="src_ig")
    assert first.json() == {"needs_name": True, "token": None, "user": None}

    r = log_in(client, code, name=" Ana ", start="src_ig")
    user = r.json()["user"]
    assert user["display_name"] == "Ana" and user["email"] == "ana@example.com" and user["on_telegram"] is False
    me = client.get("/api/me", headers={"Authorization": f"Bearer {r.json()['token']}"})
    assert me.json()["id"] == user["id"]
    with client.app.state.sessionmaker() as db:
        assert db.scalar(select(User.source)) == "ig"

    # Next time there is no question about the name, and it isn't changed.
    again = log_in(client, ask("ANA@example.com"), email="ANA@example.com", name="Mallory").json()
    assert again["user"]["id"] == user["id"] and again["user"]["display_name"] == "Ana"


def test_code_works_once(client, ask):
    code = ask()
    assert log_in(client, code, name="Ana").json()["token"]
    assert log_in(client, code, name="Ana").status_code == 400


def test_code_expires(client, ask):
    code = ask()
    age(client, timedelta(minutes=10))
    assert log_in(client, code, name="Ana").status_code == 400


def test_code_is_only_for_its_address_and_only_the_latest(client, ask):
    old = ask()
    other = ask("bo@example.com")
    assert log_in(client, other, name="Ana").status_code == 400 or other == old
    new = ask()
    assert log_in(client, old, name="Ana").status_code == 400 or old == new
    assert log_in(client, new, name="Ana").status_code == 200


def test_five_wrong_tries_end_the_code(client, ask):
    code = ask()
    for _ in range(5):
        assert log_in(client, wrong(code), name="Ana").status_code == 400
    assert log_in(client, code, name="Ana").status_code == 400


def test_asking_for_the_name_does_not_use_up_a_try(client, ask):
    code = ask()
    for _ in range(4):
        log_in(client, wrong(code))
    assert log_in(client, code).json()["needs_name"]
    assert log_in(client, code, name="Ana").json()["token"]


def test_code_is_not_stored(client, ask):
    code = ask()
    with client.app.state.sessionmaker() as db:
        assert code not in db.scalar(select(LoginCode.code_hash))


def test_limits_per_address(client, mailer):
    def request():
        return client.post("/api/auth/email/code", json={"email": "ana@example.com"}).status_code

    assert [request(), request()] == [204, 429]  # one a minute
    for _ in range(4):
        age(client, timedelta(minutes=2))
        assert request() == 204
    age(client, timedelta(minutes=2))
    assert request() == 429  # five an hour
    assert len(mailer.sent) == 5


def test_daily_limit(client, mailer, settings):
    settings.email_daily_limit = 2
    codes = [client.post("/api/auth/email/code", json={"email": f"p{i}@example.com"}).status_code for i in range(3)]
    assert codes == [204, 204, 429]


def test_limit_per_visitor(client, mailer):
    def request(i, ip):
        return client.post(
            "/api/auth/email/code", json={"email": f"p{i}@example.com"}, headers={"Fly-Client-IP": ip}
        ).status_code

    assert [request(i, "192.0.2.1") for i in range(11)] == [204] * 10 + [429]
    assert request(20, "192.0.2.2") == 204


def test_visitor_limit_window_and_ipv6():
    limit = VisitorLimit(limit=1, window_s=60)
    assert limit.allow("2001:db8::1", now=0)
    assert not limit.allow("2001:db8::2", now=1)  # the same /64 network
    assert limit.allow("2001:db8:0:1::1", now=1)
    assert limit.allow("2001:db8::1", now=61)


def test_a_failed_email_does_not_count(client, mailer):
    mailer.fails = True
    assert client.post("/api/auth/email/code", json={"email": "ana@example.com"}).status_code == 502
    mailer.fails = False
    assert client.post("/api/auth/email/code", json={"email": "ana@example.com"}).status_code == 204


def test_old_codes_are_deleted(client, ask):
    ask("old@example.com")
    age(client, timedelta(days=2))
    ask()
    with client.app.state.sessionmaker() as db:
        assert db.scalars(select(LoginCode.email)).all() == ["ana@example.com"]


def test_off_without_an_api_key(settings):
    app = create_app(settings.model_copy(update={"dev_login": False}))
    app.state.reminders = None
    client = TestClient(app)  # not entered, so the reminder loop doesn't start
    assert client.get("/api/config").json()["email_login"] is False
    assert client.post("/api/auth/email/code", json={"email": "ana@example.com"}).status_code == 404
    assert log_in(client, "123456").status_code == 404


@pytest.mark.parametrize(
    "bad", ["", "ana", "ana@", "@example.com", "ana@example", "a b@example.com", "ana@example.com\nBcc: x@y.zz",
            "аna@example.com", "a@b.com,c@d.com", "Ana <ana@example.com>", "a" * 250 + "@example.com"]
)  # fmt: skip
def test_bad_addresses(client, mailer, bad):
    assert client.post("/api/auth/email/code", json={"email": bad}).status_code == 422
    assert not mailer.sent


def test_normalize_email():
    assert normalize_email(" Ana.B+club@Mail.Example.COM ") == "ana.b+club@mail.example.com"


def test_resend_request_and_errors(caplog):
    seen = []

    def answer(request):
        seen.append(request)
        return httpx.Response(200 if len(seen) == 1 else 429, json={"message": "limit for ana@example.com"})

    mailer = Mailer("re_key", "Rozomove <hello@rozomove.com>", transport=httpx.MockTransport(answer))
    mailer.send("ana@example.com", "Hi", "Text")
    assert seen[0].headers["authorization"] == "Bearer re_key" and b'"to":["ana@example.com"]' in seen[0].content
    with pytest.raises(EmailError):
        mailer.send("ana@example.com", "Hi", "Text")
    assert "ana@" not in caplog.text and "re_key" not in caplog.text


@pytest.mark.parametrize("error, sent", [(httpx.ReadTimeout, True), (httpx.ConnectError, False)])
def test_a_slow_answer_may_still_have_been_sent(error, sent):
    def answer(request):
        raise error("ana@example.com")

    mailer = Mailer("re_key", "x", transport=httpx.MockTransport(answer))
    if sent:
        mailer.send("ana@example.com", "Hi", "Text")
    else:
        with pytest.raises(EmailError):
            mailer.send("ana@example.com", "Hi", "Text")


def test_email_users_count_in_the_sources_report(client, ask):
    from app.db import utcnow
    from app.sources import sources_report

    log_in(client, ask(), name="Ana", start="src_ig")
    with client.app.state.sessionmaker() as db:
        assert sources_report(db, utcnow()).splitlines()[1].split() == ["ig", "1", "1", "0"]
