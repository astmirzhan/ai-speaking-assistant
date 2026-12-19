from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

JSONType = JSON().with_variant(JSONB, "postgresql")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Signup(Base):
    """A person who left their contact via the «Записаться» form."""

    __tablename__ = "signups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    contact: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class User(Base):
    """A student account: email + password. consent_at is set when they agree to voice recording."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AuthSession(Base):
    """A login: the browser keeps a random token in a cookie, the database keeps only its hash."""

    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class PracticeSession(Base):
    """One finished practice: a single part or a full test, with its overall result."""

    __tablename__ = "practice_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    mode: Mapped[str] = mapped_column(String(10))  # "part" or "full"
    part: Mapped[int | None] = mapped_column(Integer, nullable=True)
    band: Mapped[float | None] = mapped_column(Float, nullable=True)  # None when a criterion could not be scored
    criteria: Mapped[dict] = mapped_column(JSONType)  # {"Fluency & Coherence": 6.0, ...}
    tags: Mapped[list] = mapped_column(JSONType, default=list)  # weak-spot tags found in this session
    result: Mapped[dict] = mapped_column(JSONType)  # the full report shown on the result page
    # done = graded; queued = answers saved, waiting for AI (limit reached / Gemini down) or a reviewer;
    # expired = nobody graded it before the audio retention period ended.
    status: Mapped[str] = mapped_column(String(20), default="done", server_default="done", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class Attempt(Base):
    """One recorded answer: which question, what was said and how it was scored."""

    __tablename__ = "attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    question_id: Mapped[str] = mapped_column(String(20), index=True)
    question: Mapped[str] = mapped_column(Text)  # text as shown, in case the bank changes later
    transcript: Mapped[str] = mapped_column(Text)
    score_json: Mapped[dict] = mapped_column(JSONType)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    practice_session_id: Mapped[int | None] = mapped_column(
        ForeignKey("practice_sessions.id", ondelete="CASCADE"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AIUsage(Base):
    """One paid Gemini operation ("stt" or "analysis"), counted for the spending limit (app/budget.py).

    Kept when an account is deleted (user_id is cleared), so the month's spending stays correct.
    """

    __tablename__ = "ai_usage"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class QueuedAudio(Base):
    """An answer recording kept on the server until its session is graded (then the file is deleted)."""

    __tablename__ = "queued_audio"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # random reference given to the browser
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    question_id: Mapped[str] = mapped_column(String(20))
    path: Mapped[str] = mapped_column(String(300))
    mime: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class AITokens(Base):
    """Tokens of one Gemini call and its price (app/usage.py); kind is the operation: stt or analysis."""

    __tablename__ = "ai_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)
    model: Mapped[str] = mapped_column(String(60))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    audio_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)  # includes «thinking» tokens
    cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)  # None: no price for the model
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
