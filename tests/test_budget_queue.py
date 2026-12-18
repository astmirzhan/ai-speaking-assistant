"""AI spending limit, the queue of ungraded sessions and manual review."""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import budget, pending
from app.db import SessionLocal
from app.models import PracticeSession, QueuedAudio
from app.services import scoring, stt

WEBM = ("answer.webm", b"fake-audio-bytes", "audio/webm;codecs=opus")


def used_now(kind: str) -> int:
    with SessionLocal() as db:
        return budget.used(db, kind, "day")


def block(monkeypatch, kind: str) -> None:
    """Set today's limit to what is already used, so the next operation does not fit."""
    env = budget.ENV[(kind, "day")]
    monkeypatch.setenv(env, str(max(used_now(kind), 1)))
    if used_now(kind) == 0:  # a limit of 1 with nothing used would still allow one call
        with SessionLocal() as db:
            budget.record(db, kind)


def lift(monkeypatch) -> None:
    for env in budget.ENV.values():
        monkeypatch.delenv(env, raising=False)


def record_part1(client) -> list[dict]:
    questions = client.get("/api/session/questions?mode=part&part=1").json()["questions"]
    answers = []
    for q in questions:
        r = client.post("/api/session/transcribe", data={"question_id": q["id"], "consent": "true"},
                        files={"audio": WEBM})
        assert r.status_code == 200, r.text
        body = r.json()
        answers.append({k: body.get(k) for k in ("question_id", "transcript", "metrics", "word_timings", "audio_ref")})
    return answers


def analyze(client, answers):
    r = client.post("/api/session/analyze", json={"mode": "part", "part": 1, "answers": answers})
    assert r.status_code == 200, r.text
    return r.json()


def get_session(session_id: int) -> PracticeSession:
    with SessionLocal() as db:
        row = db.get(PracticeSession, session_id)
        db.expunge(row)
        return row


# ---------- budget ----------

def test_budget_counts_and_blocks(client, monkeypatch):  # client: the app creates the tables
    lift(monkeypatch)
    with SessionLocal() as db:
        assert budget.available(db, "analysis")  # no limit set
        start = budget.used(db, "analysis", "day")
        budget.record(db, "analysis")
        assert budget.used(db, "analysis", "day") == start + 1
        assert budget.used(db, "analysis", "month") >= start + 1
        monkeypatch.setenv("AI_DAILY_ANALYSES", str(start + 1))
        assert not budget.available(db, "analysis")
        monkeypatch.setenv("AI_DAILY_ANALYSES", str(start + 2))
        assert budget.available(db, "analysis")
        assert not budget.available(db, "analysis", count=2)


def test_every_transcription_and_analysis_is_counted(user_client, monkeypatch):
    lift(monkeypatch)
    stt_before, analysis_before = used_now("stt"), used_now("analysis")
    result = analyze(user_client, record_part1(user_client))
    assert "band" in result and not result.get("queued")
    assert used_now("stt") == stt_before + 4
    assert used_now("analysis") == analysis_before + 1


# ---------- queue ----------

def test_stt_limit_keeps_audio_and_queues_session(user_client, monkeypatch):
    block(monkeypatch, "stt")
    answers = record_part1(user_client)
    assert all(a["audio_ref"] and a["transcript"] == "" for a in answers)
    with SessionLocal() as db:
        kept = [db.get(QueuedAudio, a["audio_ref"]) for a in answers]
        assert all(k is not None and Path(k.path).read_bytes() == WEBM[1] for k in kept)

    result = analyze(user_client, answers)
    assert result["queued"] and result["reason"] == "limit"
    assert get_session(result["session_id"]).status == "queued"
    page = user_client.get(result["result_url"])
    assert "Ответы сохранены, оценка будет чуть позже" in page.text and "report-data" not in page.text
    assert "В очереди" in user_client.get("/history").text

    # The limit is lifted (next day): the queue transcribes the audio, grades it and deletes the files.
    lift(monkeypatch)
    paths = [Path(k.path) for k in kept]
    stats = asyncio.run(pending.process_queue())
    assert stats["graded"] >= 1
    row = get_session(result["session_id"])
    assert row.status == "done" and row.band is not None
    assert all(a["transcript"] for a in row.result["answers"])
    assert not any(p.exists() for p in paths)
    assert 'id="report-data"' in user_client.get(result["result_url"]).text


def test_analysis_limit_queues_finished_transcripts(user_client, monkeypatch):
    lift(monkeypatch)
    answers = record_part1(user_client)
    block(monkeypatch, "analysis")
    result = analyze(user_client, answers)
    assert result["queued"] and result["reason"] == "limit"
    lift(monkeypatch)
    asyncio.run(pending.process_queue())
    assert get_session(result["session_id"]).status == "done"


def test_gemini_failure_queues_instead_of_error(user_client, monkeypatch):
    lift(monkeypatch)

    async def broken_stt(audio, content_type):
        raise stt.STTError("HTTP 503")

    async def broken_scoring(*args, **kwargs):
        raise scoring.ScoringError("HTTP 503")

    monkeypatch.setattr(stt, "transcribe_detailed", broken_stt)
    answers = record_part1(user_client)
    assert all(a["audio_ref"] for a in answers)
    monkeypatch.undo()
    lift(monkeypatch)

    answers = record_part1(user_client)  # Gemini is back for STT, but scoring fails
    monkeypatch.setattr(scoring, "score_part", broken_scoring)
    result = analyze(user_client, answers)
    assert result["queued"] and result["reason"] == "unavailable"
    # Still failing: the session waits in the queue.
    asyncio.run(pending.process_queue())
    assert get_session(result["session_id"]).status == "queued"


def test_audio_ref_of_another_user_is_rejected(user_client, monkeypatch):
    block(monkeypatch, "stt")
    answers = record_part1(user_client)
    with SessionLocal() as db:
        db.get(QueuedAudio, answers[0]["audio_ref"]).user_id = 999999
        db.commit()
    r = user_client.post("/api/session/analyze", json={"mode": "part", "part": 1, "answers": answers})
    assert r.status_code == 422


def test_old_queued_session_expires_and_audio_is_deleted(user_client, monkeypatch):
    block(monkeypatch, "stt")
    result = analyze(user_client, record_part1(user_client))
    with SessionLocal() as db:
        row = db.get(PracticeSession, result["session_id"])
        row.created_at = datetime.now(timezone.utc) - timedelta(days=pending.retention_days() + 1)
        paths = [Path(db.get(QueuedAudio, ref).path) for ref in pending.audio_refs(row)]
        db.commit()
    asyncio.run(pending.process_queue())
    assert get_session(result["session_id"]).status == "expired"
    assert not any(p.exists() for p in paths)
    assert "Эту тренировку не удалось оценить" in user_client.get(result["result_url"]).text


def test_deleting_account_deletes_kept_audio(user_client, monkeypatch):
    block(monkeypatch, "stt")
    answers = record_part1(user_client)
    with SessionLocal() as db:
        paths = [Path(db.get(QueuedAudio, a["audio_ref"]).path) for a in answers]
    user_client.post("/profile/delete", data={"confirm_email": user_client.email})
    assert not any(p.exists() for p in paths)


# ---------- manual review ----------

def test_review_pages_are_only_for_reviewers(user_client, monkeypatch):
    monkeypatch.delenv("REVIEWER_EMAILS", raising=False)
    assert user_client.get("/review").status_code == 404
    assert "/review" not in user_client.get("/app").text
    monkeypatch.setenv("REVIEWER_EMAILS", f"someone@else.kz, {user_client.email.upper()}")
    page = user_client.get("/review")
    assert page.status_code == 200 and "Расход Gemini" in page.text
    assert 'href="/review"' in user_client.get("/app").text


def test_manual_grade_finishes_session(user_client, monkeypatch):
    block(monkeypatch, "stt")
    result = analyze(user_client, record_part1(user_client))
    session_id = result["session_id"]
    monkeypatch.setenv("REVIEWER_EMAILS", user_client.email)

    page = user_client.get(f"/review/{session_id}")
    assert page.status_code == 200 and "<audio" in page.text
    ref = get_session(session_id).result["answers"][0]["audio_ref"]
    assert user_client.get(f"/review/audio/{ref}").content == WEBM[1]

    bad = user_client.post(f"/review/{session_id}", data={"c0": "6.5", "c1": "6.0", "c2": "", "c3": "7.0"},
                           follow_redirects=False)
    assert "e=criteria" in bad.headers["location"]

    r = user_client.post(f"/review/{session_id}", data={"c0": "6.5", "c1": "6.0", "c2": "6.5", "c3": "7.0",
                                                        "comment": "Добавляй примеры"}, follow_redirects=False)
    assert r.headers["location"] == "/review?m=graded"
    row = get_session(session_id)
    assert row.status == "done" and row.band == 6.5 and row.result["graded_by"] == "manual"
    assert row.result["feedback"] == ["Добавляй примеры"]
    assert user_client.get(f"/review/audio/{ref}").status_code == 404  # audio deleted after grading
    assert "Оценка проверяющего" in user_client.get(f"/results/{session_id}").text


def test_manual_grade_without_pronunciation_has_no_band(user_client, monkeypatch):
    block(monkeypatch, "stt")
    session_id = analyze(user_client, record_part1(user_client))["session_id"]
    monkeypatch.setenv("REVIEWER_EMAILS", user_client.email)
    user_client.post(f"/review/{session_id}", data={"c0": "6.0", "c1": "6.0", "c2": "6.0", "c3": ""})
    row = get_session(session_id)
    assert row.status == "done" and row.band is None and row.criteria["Pronunciation"] is None


@pytest.mark.parametrize("value", ["9.5", "6.3", "abc"])
def test_manual_grade_rejects_wrong_bands(user_client, monkeypatch, value):
    block(monkeypatch, "stt")
    session_id = analyze(user_client, record_part1(user_client))["session_id"]
    monkeypatch.setenv("REVIEWER_EMAILS", user_client.email)
    r = user_client.post(f"/review/{session_id}", data={"c0": value, "c1": "6.0", "c2": "6.0", "c3": "6.0"},
                         follow_redirects=False)
    assert "e=criteria" in r.headers["location"]
    assert get_session(session_id).status == "queued"
