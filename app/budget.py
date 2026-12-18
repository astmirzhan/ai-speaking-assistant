"""Spending limit for Gemini: how many paid AI operations the site may run per day and per month.

Two kinds of operation are counted:
  stt       one answer sent for speech recognition (+ the pronunciation listening pass),
  analysis  one finished session sent to the AI examiner (the whole part or full test at once).

Limits come from .env; 0 or empty means «no limit». When a limit is reached the site stops calling
Gemini: answers are kept and the session waits in the queue (see app/pending.py) until the next
day/month or until someone grades it by hand. This is a guard inside the app; the real money cap
is the budget on the Google account that owns the key (see README, «Лимит трат»).
"""

import os

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AIUsage
from app.timeutil import day_start_utc, month_start_utc

KINDS = ("stt", "analysis")
PERIODS = ("day", "month")
ENV = {
    ("stt", "day"): "AI_DAILY_TRANSCRIPTIONS",
    ("stt", "month"): "AI_MONTHLY_TRANSCRIPTIONS",
    ("analysis", "day"): "AI_DAILY_ANALYSES",
    ("analysis", "month"): "AI_MONTHLY_ANALYSES",
}
LABELS = {"stt": "Распознавание ответов", "analysis": "AI-разборы тренировок"}


def limit(kind: str, period: str) -> int:
    """Read at call time, so a changed .env value works after a restart and tests can patch it."""
    try:
        return max(int(os.getenv(ENV[(kind, period)], "0") or 0), 0)
    except ValueError:
        return 0


def used(db: Session, kind: str, period: str) -> int:
    since = day_start_utc() if period == "day" else month_start_utc()
    return db.scalar(select(func.count()).select_from(AIUsage)
                     .where(AIUsage.kind == kind, AIUsage.created_at >= since)) or 0


def available(db: Session, kind: str, count: int = 1) -> bool:
    """True if `count` more operations fit into every limit that is set."""
    for period in PERIODS:
        cap = limit(kind, period)
        if cap and used(db, kind, period) + count > cap:
            return False
    return True


def record(db: Session, kind: str, user_id: int | None = None, count: int = 1) -> None:
    """Count operations that were actually sent to Gemini (successful or not: both cost money)."""
    db.add_all(AIUsage(kind=kind, user_id=user_id) for _ in range(count))
    db.commit()


def summary(db: Session) -> list[dict]:
    """Rows for the review page: used / limit for today and this month."""
    rows = []
    for kind in KINDS:
        row = {"kind": kind, "label": LABELS[kind]}
        for period in PERIODS:
            row[period] = {"used": used(db, kind, period), "limit": limit(kind, period)}
        rows.append(row)
    return rows
