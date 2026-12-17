import pytest
from sqlalchemy import select

from app import main
from app.db import SessionLocal
from app.models import Attempt, Signup
from app.questions import QUESTIONS, make_id, random_question
from app.services.scoring import CRITERIA, overall_band

WEBM = ("answer.webm", b"fake-audio-bytes", "audio/webm;codecs=opus")


def post_answer(client, question_id, audio=WEBM):
    return client.post(
        "/api/analyze",
        data={"question_id": question_id, "consent": "true"},
        files={"audio": audio},
    )


# Pages


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_index_renders_question_with_id(client):
    response = client.get("/")
    assert response.status_code == 200
    assert 'data-question-id="p' in response.text
    assert 'id="record-btn"' in response.text


@pytest.mark.parametrize("part", [1, 2, 3])
def test_question_api_filters_by_part(client, part):
    body = client.get(f"/api/question?part={part}").json()
    assert body["part"] == part
    assert body["id"].startswith(f"p{part}-")


def test_question_api_rejects_unknown_part(client):
    assert client.get("/api/question?part=4").status_code == 422


# Answer analysis


def test_analyze_returns_review_and_saves_attempt(client):
    question = random_question(2)
    response = post_answer(client, question["id"])
    assert response.status_code == 200
    body = response.json()
    assert body["question_id"] == question["id"]
    assert body["transcript"]
    assert set(body["criteria"]) == set(CRITERIA)
    assert body["band"] == overall_band(body["criteria"])
    assert body["feedback"]

    with SessionLocal() as db:
        saved = db.scalars(select(Attempt).where(Attempt.question_id == question["id"])).all()
    assert saved and saved[-1].question == question["text"]
    assert saved[-1].score_json["band"] == body["band"]


def test_analyze_accepts_safari_mp4(client):
    audio = ("answer.m4a", b"fake-audio-bytes", "audio/mp4")
    assert post_answer(client, QUESTIONS[0]["id"], audio).status_code == 200


def test_analyze_unknown_question(client):
    assert post_answer(client, "p1-nope").status_code == 404


def test_analyze_requires_question_id(client):
    response = client.post("/api/analyze", files={"audio": WEBM})
    assert response.status_code == 422


def test_analyze_rejects_non_audio(client):
    file = ("notes.txt", b"hello", "text/plain")
    assert post_answer(client, QUESTIONS[0]["id"], file).status_code == 415


def test_analyze_rejects_empty_audio(client):
    audio = ("answer.webm", b"", "audio/webm")
    assert post_answer(client, QUESTIONS[0]["id"], audio).status_code == 400


def test_analyze_rejects_too_large(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_AUDIO_BYTES", 10)
    audio = ("answer.webm", b"x" * 11, "audio/webm")
    assert post_answer(client, QUESTIONS[0]["id"], audio).status_code == 413


# Sign up


def test_signup_saves_normalized_phone(client):
    response = client.post("/api/signup", json={"name": "  Aida  ", "contact": "+7 700 123 45 67"})
    assert response.status_code == 201
    with SessionLocal() as db:
        row = db.get(Signup, response.json()["id"])
    assert (row.name, row.contact) == ("Aida", "+77001234567")


@pytest.mark.parametrize("contact", ["@aida_k", "aida@example.com"])
def test_signup_accepts_telegram_and_email(client, contact):
    assert client.post("/api/signup", json={"name": "Aida", "contact": contact}).status_code == 201


@pytest.mark.parametrize(
    "payload",
    [{"name": "A", "contact": "@aida_k"}, {"name": "Aida", "contact": "hello"}],
)
def test_signup_rejects_invalid(client, payload):
    assert client.post("/api/signup", json=payload).status_code == 422


# Scoring and question bank


@pytest.mark.parametrize(
    ("bands", "expected"),
    [
        ((6.0, 6.0, 6.0, 6.0), 6.0),
        ((6.5, 6.0, 6.5, 7.0), 6.5),  # 6.5
        ((6.0, 6.0, 5.5, 6.0), 6.0),  # 5.875 -> 6.0
        ((5.5, 5.0, 5.0, 5.5), 5.5),  # 5.25 -> 5.5
        ((5.5, 5.0, 5.0, 5.0), 5.0),  # 5.125 -> 5.0
        ((6.0, 5.5, 5.5, 5.5), 5.5),  # 5.625 -> 5.5
        ((6.0, 6.0, 5.5, 5.5), 6.0),  # 5.75 -> 6.0
    ],
)
def test_overall_band_rounding(bands, expected):
    assert overall_band(dict(zip(CRITERIA, bands))) == expected


def test_question_bank_has_all_parts():
    for part in (1, 2, 3):
        assert any(q["part"] == part for q in QUESTIONS)
    assert all(q["bullets"] for q in QUESTIONS if q["part"] == 2)


def test_question_ids_are_unique_and_short():
    ids = [q["id"] for q in QUESTIONS]
    assert len(ids) == len(set(ids)), "duplicate question (same part, topic and text)"
    assert all(len(i) <= 20 for i in ids)


def test_question_id_does_not_depend_on_position():
    q = QUESTIONS[5]
    assert q["id"] == make_id(q["part"], q["topic"], q["text"])
