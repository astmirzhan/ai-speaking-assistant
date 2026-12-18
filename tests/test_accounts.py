"""Accounts, page access, the practice -> result -> history cycle and «Удалить мои данные»."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, inspect, select, text

from app import auth, main, schema_upgrade
from app.db import SessionLocal
from app.main import app
from app.models import Attempt, PracticeSession, User
from app.questions import session_questions

WEBM = ("answer.webm", b"fake-audio-bytes", "audio/webm;codecs=opus")


def new_email() -> str:
    return f"user-{uuid4().hex[:8]}@example.com"


def register(client, email=None, password="secret123", password2=None, consent=True):
    data = {"email": email or new_email(), "password": password, "password2": password2 or password}
    if consent:
        data["consent"] = "true"
    return client.post("/register", data=data, follow_redirects=False)


def finish_part1(client) -> dict:
    """Answer all Part 1 questions (STT and scoring are mocked) and return the analyze response."""
    questions = client.get("/api/session/questions?mode=part&part=1").json()["questions"]
    answers = []
    for q in questions:
        r = client.post("/api/session/transcribe", data={"question_id": q["id"], "consent": "true"},
                        files={"audio": WEBM})
        assert r.status_code == 200, r.text
        body = r.json()
        answers.append({"question_id": q["id"], "transcript": body["transcript"], "metrics": body["metrics"],
                        "word_timings": body["word_timings"]})
    r = client.post("/api/session/analyze", json={"mode": "part", "part": 1, "answers": answers})
    assert r.status_code == 200, r.text
    return r.json()


# ---------- passwords ----------

def test_password_is_hashed_and_verified():
    stored = auth.hash_password("secret123")
    assert "secret123" not in stored and stored.startswith("scrypt$")
    assert auth.verify_password("secret123", stored)
    assert not auth.verify_password("wrong-pass", stored)


@pytest.mark.parametrize("url", ["//evil.com", "https://evil.com", "", None, "\\\\evil"])
def test_safe_next_blocks_other_sites(url):
    assert auth.safe_next(url) == "/app"


# ---------- register / login / logout ----------

def test_register_logs_in_and_opens_app(client):
    r = register(client)
    assert r.status_code == 303 and r.headers["location"] == "/app"
    assert auth.COOKIE_NAME in r.cookies or client.cookies.get(auth.COOKIE_NAME)
    assert client.get("/app").status_code == 200


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"password": "short"}, "не короче 8"),
    ({"password2": "different123"}, "не совпадают"),
    ({"email": "not-an-email"}, "корректный email"),
])
def test_register_rejects_bad_input(client, kwargs, message):
    r = register(client, **kwargs)
    assert r.status_code == 200 and message in r.text


def test_register_rejects_taken_email(client):
    email = new_email()
    register(client, email=email)
    with TestClient(app) as other:
        r = register(other, email=email.upper())  # emails are case-insensitive
    assert "уже зарегистрирован" in r.text


def test_login_logout(client):
    email = new_email()
    register(client, email=email)
    client.post("/logout")
    assert client.get("/app", follow_redirects=False).status_code == 303

    bad = client.post("/login", data={"email": email, "password": "wrong-pass"}, follow_redirects=False)
    assert bad.status_code == 200 and "Неверный email или пароль" in bad.text

    ok = client.post("/login", data={"email": email, "password": "secret123", "next": "/history"},
                     follow_redirects=False)
    assert ok.status_code == 303 and ok.headers["location"] == "/history"


@pytest.mark.parametrize("path", ["/app", "/history", "/profile", "/practice?mode=part&part=2", "/results/1"])
def test_pages_send_guests_to_login(client, path):
    r = client.get(path, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login?next=")


def test_logged_in_user_skips_landing(user_client):
    r = user_client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/app"


# ---------- recording needs an account and consent ----------

def test_transcribe_requires_login(client):
    q = session_questions(1)[0]
    r = client.post("/api/session/transcribe", data={"question_id": q["id"], "consent": "true"},
                    files={"audio": WEBM})
    assert r.status_code == 401


def test_transcribe_requires_saved_consent(client):
    register(client, consent=False)
    q = session_questions(1)[0]
    data = {"question_id": q["id"], "consent": "true"}
    assert client.post("/api/session/transcribe", data=data, files={"audio": WEBM}).status_code == 400
    assert client.post("/api/me/consent").status_code == 200  # first recording on the practice page
    assert client.post("/api/session/transcribe", data=data, files={"audio": WEBM}).status_code == 200


# ---------- practice -> result -> history ----------

def test_session_is_saved_for_the_user_and_shown_in_history(user_client):
    report = finish_part1(user_client)
    assert report["result_url"] == f"/results/{report['session_id']}"

    page = user_client.get(report["result_url"])
    assert page.status_code == 200 and 'id="report-data"' in page.text

    with SessionLocal() as db:
        row = db.get(PracticeSession, report["session_id"])
        user = db.scalar(select(User).where(User.email == user_client.email))
        attempts = db.scalars(select(Attempt).where(Attempt.practice_session_id == row.id)).all()
    assert row.user_id == user.id and row.band == report["band"]
    assert len(attempts) == 4 and all(a.user_id == user.id for a in attempts)

    history = user_client.get("/history").text
    assert f'href="/results/{row.id}"' in history


def test_someone_elses_result_is_not_found(user_client):
    report = finish_part1(user_client)
    with TestClient(app) as other:
        register(other)
        assert other.get(report["result_url"]).status_code == 404


def test_history_chart_appears_after_two_sessions(user_client):
    finish_part1(user_client)
    finish_part1(user_client)
    assert "<polyline" in user_client.get("/history").text


def test_daily_limit(user_client, monkeypatch):
    monkeypatch.setattr(main, "DAILY_SESSION_LIMIT", 1)
    finish_part1(user_client)
    q = session_questions(1)[0]
    r = user_client.post("/api/session/transcribe", data={"question_id": q["id"], "consent": "true"},
                         files={"audio": WEBM})
    assert r.status_code == 429


# ---------- profile ----------

def test_consent_can_be_withdrawn(user_client):
    user_client.post("/profile/consent", data={"consent": "false"})
    with SessionLocal() as db:
        assert db.scalar(select(User).where(User.email == user_client.email)).consent_at is None


def test_delete_my_data(user_client):
    report = finish_part1(user_client)
    wrong = user_client.post("/profile/delete", data={"confirm_email": "other@example.com"},
                             follow_redirects=False)
    assert wrong.headers["location"] == "/profile?m=confirm"

    r = user_client.post("/profile/delete", data={"confirm_email": user_client.email}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/?deleted=1"
    with SessionLocal() as db:
        assert db.scalar(select(User).where(User.email == user_client.email)) is None
        assert db.get(PracticeSession, report["session_id"]) is None
        assert not db.scalars(select(Attempt).where(Attempt.practice_session_id == report["session_id"])).all()
    assert user_client.get("/app", follow_redirects=False).status_code == 303


# ---------- database upgrade on the server ----------

def test_schema_upgrade_adds_columns_to_old_attempts_table(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    meta = MetaData()
    Table("users", meta, Column("id", Integer, primary_key=True))
    Table("practice_sessions", meta, Column("id", Integer, primary_key=True))
    Table("attempts", meta, Column("id", Integer, primary_key=True), Column("question_id", String(20)))
    meta.create_all(engine)

    assert set(schema_upgrade.upgrade(engine)) == {"attempts.user_id", "attempts.practice_session_id",
                                                   "practice_sessions.status"}
    columns = {c["name"] for c in inspect(engine).get_columns("attempts")}
    assert {"user_id", "practice_session_id"} <= columns
    assert schema_upgrade.upgrade(engine) == []  # second run changes nothing


def test_schema_upgrade_makes_band_nullable_and_keeps_rows(tmp_path):
    from app.db import Base

    engine = create_engine(f"sqlite:///{tmp_path / 'band.db'}")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:  # recreate practice_sessions the way the first version did: band NOT NULL
        conn.execute(text("DROP TABLE practice_sessions"))
        conn.execute(text(
            "CREATE TABLE practice_sessions (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),"
            " mode VARCHAR(10) NOT NULL, part INTEGER, band FLOAT NOT NULL, criteria JSON NOT NULL,"
            " tags JSON NOT NULL, result JSON NOT NULL, created_at DATETIME NOT NULL)"))
        conn.execute(text("INSERT INTO users (id, email, password_hash, created_at) VALUES (1, 'a@b.kz', 'x', '2026-12-17')"))
        conn.execute(text("INSERT INTO practice_sessions VALUES (1, 1, 'part', 1, 6.5, '{}', '[]', '{}', '2026-12-17')"))

    assert "practice_sessions.band nullable" in schema_upgrade.upgrade(engine)
    band = next(c for c in inspect(engine).get_columns("practice_sessions") if c["name"] == "band")
    assert band["nullable"]
    with engine.begin() as conn:
        assert conn.execute(text("SELECT band FROM practice_sessions WHERE id = 1")).scalar() == 6.5
        conn.execute(text("INSERT INTO practice_sessions (id, user_id, mode, part, band, criteria, tags, result, created_at)"
                          " VALUES (2, 1, 'full', NULL, NULL, '{}', '[]', '{}', '2026-12-18')"))
    attempts_fk = inspect(engine).get_foreign_keys("attempts")
    assert any(fk["referred_table"] == "practice_sessions" for fk in attempts_fk)
    assert schema_upgrade.upgrade(engine) == []
