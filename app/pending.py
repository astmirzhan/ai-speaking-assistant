"""Backup plan: the queue of sessions that could not be graded right away.

A session goes into the queue (status "queued") when the AI spending limit is reached or Gemini
does not answer. Nothing is lost:
  * answers that could not be transcribed are kept as audio files on the server (uploads/pending/);
  * process_queue() runs every QUEUE_INTERVAL_MIN minutes and grades queued sessions with the AI as
    soon as the limit allows and Gemini answers again;
  * a reviewer (REVIEWER_EMAILS in .env) can also grade a queued session by hand on /review.
Audio files are deleted as soon as the session is graded, or after PENDING_AUDIO_DAYS days
(then the session becomes "expired" and the student sees that it could not be graded).
"""

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import budget
from app.db import SessionLocal
from app.models import Attempt, PracticeSession, QueuedAudio
from app.questions import find_question
from app.services import scoring, stt
from app.session_scoring import score_session, session_prompts

logger = logging.getLogger(__name__)

EXTENSIONS = {"audio/webm": "webm", "audio/mp4": "mp4", "audio/ogg": "ogg", "audio/mpeg": "mp3",
              "audio/wav": "wav", "audio/x-wav": "wav"}
_lock = asyncio.Lock()


def pending_dir() -> Path:
    return Path(os.getenv("PENDING_AUDIO_DIR", "uploads/pending"))


def retention_days() -> int:
    try:
        return max(int(os.getenv("PENDING_AUDIO_DAYS", "14") or 14), 1)
    except ValueError:
        return 14


# ---------- audio kept for later ----------

def store_audio(db: Session, user_id: int, question_id: str, data: bytes, mime: str) -> str:
    ref = uuid4().hex
    folder = pending_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{ref}.{EXTENSIONS.get(mime, 'bin')}"
    path.write_bytes(data)
    db.add(QueuedAudio(id=ref, user_id=user_id, question_id=question_id, path=str(path), mime=mime))
    db.commit()
    return ref


def delete_audio(db: Session, refs: list[str]) -> None:
    for ref in refs:
        row = db.get(QueuedAudio, ref)
        if row is None:
            continue
        Path(row.path).unlink(missing_ok=True)
        db.delete(row)
    db.commit()


def audio_refs(session: PracticeSession) -> list[str]:
    return [a["audio_ref"] for a in (session.result or {}).get("answers", []) if a.get("audio_ref")]


# ---------- putting a session into the queue and taking it out ----------

def queue_session(db: Session, user_id: int, mode: str, part: int | None, answers: list[dict], reason: str) -> int:
    """answers: [{question_id, transcript, metrics, word_timings, audio_ref}] in session order."""
    questions = [find_question(a["question_id"]) for a in answers]
    prompts = session_prompts(mode, questions)
    result = {
        "mode": mode, "part": part, "answer_count": len(answers), "queued": True, "reason": reason,
        "answers": [{**a, "part": q["part"], "question": prompt} for a, q, prompt in zip(answers, questions, prompts)],
    }
    row = PracticeSession(user_id=user_id, mode=mode, part=part, band=None, criteria={}, tags=[],
                          result=result, status="queued")
    db.add(row)
    db.commit()
    return row.id


def finish_session(db: Session, row: PracticeSession, report: dict, tags: list[str]) -> None:
    """Store the grade (AI or manual), save the answers and delete the kept audio."""
    refs = audio_refs(row)
    row.result = report  # a new dict, so SQLAlchemy sees the change
    row.band = report.get("band")
    row.criteria = report.get("criteria") or {}
    row.tags = tags
    row.status = "done"
    review = (report.get("parts") or [{}])[0]
    db.add_all(Attempt(question_id=a["question_id"], question=a["question"], transcript=a.get("transcript", ""),
                       score_json=review or {"manual": True, "criteria": row.criteria}, user_id=row.user_id,
                       practice_session_id=row.id)
               for a in report.get("answers", []))
    db.commit()
    delete_audio(db, refs)


def expire_old(db: Session) -> int:
    limit = datetime.now(timezone.utc) - timedelta(days=retention_days())
    rows = db.scalars(select(PracticeSession).where(PracticeSession.status == "queued",
                                                    PracticeSession.created_at < limit)).all()
    for row in rows:
        refs = audio_refs(row)
        row.status = "expired"
        row.result = {**row.result, "expired": True}
        db.commit()
        delete_audio(db, refs)
    # Audio whose session was never created (the student left in the middle of a test).
    stale = db.scalars(select(QueuedAudio).where(QueuedAudio.created_at < limit)).all()
    delete_audio(db, [a.id for a in stale])
    return len(rows)


# ---------- delayed AI grading ----------

async def grade_with_ai(db: Session, row: PracticeSession) -> str:
    """Try to finish one queued session with the AI. Returns "graded", "waiting" or "manual"."""
    answers = [dict(a) for a in row.result.get("answers", [])]
    for answer in answers:
        if answer.get("transcript", "").strip() or not answer.get("audio_ref"):
            continue
        if not budget.available(db, "stt"):
            return "waiting"
        audio = db.get(QueuedAudio, answer["audio_ref"])
        if audio is None or not Path(audio.path).exists():
            return "manual"
        budget.record(db, "stt", row.user_id)
        try:
            with budget.tracked(db, "stt", row.user_id):
                recognized = await stt.transcribe_detailed(Path(audio.path).read_bytes(), audio.mime)
        except stt.STTError as e:
            logger.warning("queued transcription failed: %s", e)
            return "waiting"
        if not recognized["text"].strip():
            row.result = {**row.result, "needs_manual": True}
            db.commit()
            return "manual"
        answer.update(transcript=recognized["text"].strip(), metrics=stt.speech_metrics(recognized),
                      word_timings=recognized["words"])
        row.result = {**row.result, "answers": answers}  # keep progress if the next answer fails
        db.commit()

    if not budget.available(db, "analysis"):
        return "waiting"
    budget.record(db, "analysis", row.user_id)
    try:
        with budget.tracked(db, "analysis", row.user_id):
            report, tags = await score_session(row.mode, row.part, answers)
    except scoring.ScoringError as e:
        logger.warning("queued scoring failed: %s", e)
        return "waiting"
    finish_session(db, row, report, tags)
    return "graded"


async def process_queue(max_sessions: int = 20) -> dict:
    """Grade what the limits allow, oldest first. Safe to call often; one run at a time."""
    if _lock.locked():
        return {"skipped": True}
    async with _lock:
        stats = {"graded": 0, "waiting": 0, "manual": 0, "expired": 0}
        db = SessionLocal()
        try:
            stats["expired"] = expire_old(db)
            rows = db.scalars(select(PracticeSession).where(PracticeSession.status == "queued")
                              .order_by(PracticeSession.created_at).limit(max_sessions)).all()
            for row in rows:
                if row.result.get("needs_manual"):
                    stats["manual"] += 1
                    continue
                outcome = await grade_with_ai(db, row)
                stats[outcome] += 1
                if outcome == "waiting":  # limit reached or Gemini still down: the rest will wait too
                    stats["waiting"] += len(rows) - sum(stats[k] for k in ("graded", "waiting", "manual"))
                    break
        finally:
            db.close()
        if stats["graded"] or stats["expired"]:
            logger.info("queue: %s", stats)
        return stats


async def run_forever() -> None:
    """Background loop started by the app (QUEUE_INTERVAL_MIN, 0 = off)."""
    interval = float(os.getenv("QUEUE_INTERVAL_MIN", "15") or 0)
    if interval <= 0:
        return
    while True:
        try:
            await process_queue()
        except Exception:  # never let the loop die; the next run tries again
            logger.exception("queue run failed")
        await asyncio.sleep(interval * 60)
