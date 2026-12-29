"""Forgotten passwords and confirming an email address."""

import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from frontdesk import accounts, config, db, messaging
from tests.conftest import sign_up


@pytest.fixture
def mailbox(monkeypatch):
    """The server can send email. Every email lands in this list."""
    sent = []
    monkeypatch.setattr(config, "MAIL", {"host": "smtp.example.com", "from": "desk@example.com"})
    monkeypatch.setattr(messaging, "send_email", lambda settings, item, invite: sent.append(item))
    return sent


def code_in(mail, kind):
    return re.search(rf"http://testserver/#{kind}=(\S+)", mail["body"])[1]


def log_in(password):
    from frontdesk.main import app
    return TestClient(app).post("/api/login", json={"email": "owner@example.com", "password": password}).status_code


def test_a_new_password_works_and_logs_everyone_out(mailbox):
    owner = sign_up()
    assert owner.post("/api/forgot", json={"email": " Owner@example.com "}).json() == {"mail": True}
    code = code_in(mailbox[-1], "reset")
    assert mailbox[-1]["recipient"] == "owner@example.com"
    assert code not in str(db.all_rows("SELECT * FROM links"))   # only a hash is kept

    phone = TestClient(owner.app)
    assert phone.post("/api/reset", json={"code": code, "password": "short"}).status_code == 422
    assert phone.post("/api/reset", json={"code": code, "password": "new password"}).status_code == 200
    assert phone.get("/api/me").status_code == 200
    assert owner.get("/api/me").status_code == 401
    assert (log_in("password1"), log_in("new password")) == (400, 200)
    assert "was changed" in mailbox[-1]["subject"]
    assert phone.post("/api/reset", json={"code": code, "password": "third password"}).status_code == 400


def test_nobody_can_find_out_who_has_an_account(mailbox):
    owner = sign_up()
    mailbox.clear()
    answers = [owner.post("/api/forgot", json={"email": e}) for e in ("owner@example.com", "stranger@example.com")]
    assert answers[0].json() == answers[1].json() and answers[0].status_code == answers[1].status_code
    assert [m["recipient"] for m in mailbox] == ["owner@example.com"]


def test_links_expire_and_a_new_one_replaces_the_old(mailbox, monkeypatch):
    owner = sign_up()
    codes = []
    for _ in range(2):
        owner.post("/api/forgot", json={"email": "owner@example.com"})
        codes.append(code_in(mailbox[-1], "reset"))
    assert accounts.use_link(codes[0], "reset") is None
    assert accounts.use_link(codes[1], "confirm") is None   # the wrong kind of link
    later = db.now() + 3601
    monkeypatch.setattr(db, "now", lambda: later)
    assert accounts.use_link(codes[1], "reset") is None


def test_one_address_cannot_be_flooded(mailbox):
    owner = sign_up()
    mailbox.clear()
    for _ in range(6):
        owner.post("/api/forgot", json={"email": "owner@example.com"})
    assert len(mailbox) == 3


def test_email_must_be_confirmed_before_sending_to_others(mailbox):
    owner = sign_up()
    twilio = {"sid": "AC" + "0" * 32, "token": "x" * 20, "number": "+447700900123"}
    assert owner.get("/api/me").json()["must_confirm"]
    assert owner.put("/api/connections/twilio", json=twilio).status_code == 403
    owner.post("/api/confirm/send")
    assert len(mailbox) == 2
    assert owner.post("/api/confirm", json={"code": code_in(mailbox[0], "confirm")}).status_code == 400
    assert owner.post("/api/confirm", json={"code": code_in(mailbox[1], "confirm")}).status_code == 200
    assert not owner.get("/api/me").json()["must_confirm"]
    assert owner.put("/api/connections/twilio", json=twilio).status_code == 200


def test_the_real_owner_of_an_address_can_take_it_back(mailbox):
    """Someone signs up with another person's email. A reset must shut every door they left open."""
    sign_up()
    before = db.business_by("email", "owner@example.com")
    accounts.set_password(before["id"], "new password")
    after = db.business_by("email", "owner@example.com")
    assert after["confirmed"] and after["connector_token"] != before["connector_token"]
    accounts.set_password(before["id"], "another one")   # a normal reset leaves the links alone
    assert db.business_by("email", "owner@example.com")["connector_token"] == after["connector_token"]


def test_without_a_mail_server(owner, monkeypatch, capsys):
    assert not owner.get("/api/me").json()["must_confirm"]
    owner.post("/api/forgot", json={"email": "owner@example.com"})
    assert "#reset=" not in capsys.readouterr().out          # a real website never prints the link
    monkeypatch.setattr(config, "PUBLIC_URL", "http://localhost:8000")
    assert owner.post("/api/forgot", json={"email": "owner@example.com"}).json() == {"mail": False}
    assert "http://localhost:8000/#reset=" in capsys.readouterr().out


def test_an_older_database_is_upgraded(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "old")
    (tmp_path / "old").mkdir()
    con = sqlite3.connect(tmp_path / "old" / "frontdesk.db")
    con.executescript(re.sub(r" *confirmed INTEGER.*\n", "", db.SCHEMA))
    con.execute("INSERT INTO businesses (slug, email, password, name, profile, connector_token, calendar_token, "
                "created_at) VALUES ('a', 'a@example.com', 'x', 'A', '{}', 'c', 'd', 1)")
    con.commit()
    con.close()
    db.init()
    db.init()
    assert db.business_by("email", "a@example.com")["confirmed"] == 1
