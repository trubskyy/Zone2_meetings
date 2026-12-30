import time
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.db import make_sessionmaker, utcnow
from app.models import Attendance, Meeting, User
from app.sources import source_from_start, sources_report
from tests.test_telegram_auth import make_init_data, make_widget


@pytest.mark.parametrize(
    "start, source",
    [("src_ig", "ig"), ("src_IG", "ig"), ("src_yt-shorts_2", "yt-shorts_2"), ("m12_abc", None), ("src_", None),
     ("src_" + "x" * 33, None), ("src_a b", None), ("src_ig\n", None), ("", None), (None, None)],
)
def test_source_from_start(start, source):
    assert source_from_start(start) == source


def sign_in(client, how, telegram_id, start):
    """The Mini App and the web login both send the link's payload next to Telegram's signed data."""
    person = {"id": telegram_id, "first_name": "Ana"}
    if how == "webapp":
        r = client.post("/api/auth/telegram-webapp", json={"init_data": make_init_data(person), "start": start})
    else:
        widget = make_widget({**person, "auth_date": int(time.time())})
        r = client.post("/api/auth/telegram-login", json={**widget, "start": start})
    assert r.status_code == 200, r.text
    with client.app.state.sessionmaker() as db:
        return db.scalar(select(User.source).where(User.telegram_id == telegram_id))


@pytest.mark.parametrize("how", ["webapp", "widget"])
def test_first_sign_in_decides_the_source(client, how):
    assert sign_in(client, how, 1, "src_ig") == "ig"
    assert sign_in(client, how, 1, "src_tt") == "ig"
    assert sign_in(client, how, 2, None) is None
    assert sign_in(client, how, 2, "src_tt") is None  # they were already here
    assert sign_in(client, how, 3, "m5_code") is None


def test_report_counts_people_per_source():
    now = utcnow()
    with make_sessionmaker("sqlite://")() as db:
        old, new = now - timedelta(days=30), now - timedelta(days=1)
        ig = [User(telegram_id=i, display_name="Ana", source="ig", created_at=c) for i, c in ((1, old), (2, new))]
        db.add_all([*ig, User(telegram_id=3, display_name="Bo"), User(telegram_id=-4, display_name="Dev", source="ig")])
        for _ in range(2):  # two sessions, still one person
            m = Meeting(title="Ride", host=ig[0], starts_at=old)
            m.attendances = [Attendance(user=ig[0], tracked_seconds=60), Attendance(user=ig[1])]
            db.add(m)
        db.commit()
        report = sources_report(db, now)
    assert [line.split() for line in report.splitlines()[1:]] == [["ig", "2", "1", "1"], ["(unknown)", "1", "1", "0"]]
    assert "Ana" not in report
