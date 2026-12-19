"""Spending limit for Gemini: how many paid AI operations the site may run per day and per month.

Two kinds of operation are counted:
  stt       one answer sent for speech recognition (+ the pronunciation listening pass),
  analysis  one finished session sent to the AI examiner (the whole part or full test at once).

Limits come from .env; 0 or empty means «no limit». Besides the counts there are money limits
(AI_DAILY_BUDGET_USD, AI_MONTHLY_BUDGET_USD): they use the token counter (app/usage.py) and the
prices in AI_PRICES, so they only count calls whose model has a price. When a limit is reached the site stops calling
Gemini: answers are kept and the session waits in the queue (see app/pending.py) until the next
day/month or until someone grades it by hand. This is a guard inside the app; the real money cap
is the budget on the Google account that owns the key (see README, «Лимит трат»).
"""

import os
from contextlib import contextmanager

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app import usage
from app.models import AITokens, AIUsage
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


MONEY_ENV = {"day": "AI_DAILY_BUDGET_USD", "month": "AI_MONTHLY_BUDGET_USD"}


def since(period: str):
    return day_start_utc() if period == "day" else month_start_utc()


def limit(kind: str, period: str) -> int:
    """Read at call time, so a changed .env value works after a restart and tests can patch it."""
    try:
        return max(int(os.getenv(ENV[(kind, period)], "0") or 0), 0)
    except ValueError:
        return 0


def used(db: Session, kind: str, period: str) -> int:
    return db.scalar(select(func.count()).select_from(AIUsage)
                     .where(AIUsage.kind == kind, AIUsage.created_at >= since(period))) or 0


def money_limit(period: str) -> float:
    try:
        return max(float(os.getenv(MONEY_ENV[period], "0") or 0), 0.0)
    except ValueError:
        return 0.0


def spent(db: Session, period: str) -> float:
    """Dollars spent in the period (calls of models without a price count as 0)."""
    return float(db.scalar(select(func.coalesce(func.sum(AITokens.cost_usd), 0.0))
                           .where(AITokens.created_at >= since(period))) or 0.0)


def available(db: Session, kind: str, count: int = 1) -> bool:
    """True if `count` more operations fit into every limit that is set (counts and money)."""
    for period in PERIODS:
        cap = money_limit(period)
        if cap and spent(db, period) >= cap:
            return False
    for period in PERIODS:
        cap = limit(kind, period)
        if cap and used(db, kind, period) + count > cap:
            return False
    return True


def counting_disabled() -> bool:
    """Demo mode (AI_MOCK=1) sends nothing to Gemini, so it must not use up limits or skew prices.

    Tests switch counting back on with AI_COUNT_MOCK_USAGE=1 to check the limits themselves.
    """
    from app.services import ai_config as cfg

    return cfg.AI_MOCK and os.getenv("AI_COUNT_MOCK_USAGE") != "1"


def record(db: Session, kind: str, user_id: int | None = None, count: int = 1) -> None:
    """Count operations that were actually sent to Gemini (successful or not: both cost money)."""
    if counting_disabled():
        return
    db.add_all(AIUsage(kind=kind, user_id=user_id) for _ in range(count))
    db.commit()


def record_tokens(db: Session, kind: str, calls: list[dict], user_id: int | None = None) -> None:
    """Save the calls collected by usage.collect() with their price."""
    if not calls:
        return
    table = usage.prices()
    db.add_all(AITokens(kind=kind, model=c["model"], input_tokens=c["input_tokens"],
                        audio_tokens=c["audio_tokens"], output_tokens=c["output_tokens"],
                        cost_usd=usage.cost(c, table), user_id=user_id) for c in calls)
    db.commit()


@contextmanager
def tracked(db: Session, kind: str, user_id: int | None = None):
    """Save the tokens of the Gemini calls made inside the block, even if the block fails."""
    with usage.collect() as calls:
        try:
            yield
        finally:
            record_tokens(db, kind, calls, user_id)


def token_summary(db: Session) -> dict:
    """Tokens and dollars for today and this month: by operation and by model (for /review)."""
    def totals(period: str, group):
        rows = db.execute(
            select(group, func.count(), func.sum(AITokens.input_tokens), func.sum(AITokens.audio_tokens),
                   func.sum(AITokens.output_tokens), func.sum(AITokens.cost_usd),
                   func.sum(case((AITokens.cost_usd.is_(None), 1), else_=0)))
            .where(AITokens.created_at >= since(period)).group_by(group).order_by(group)).all()
        return [{"name": name, "calls": calls, "input": int(i or 0), "audio": int(a or 0), "output": int(o or 0),
                 "cost": float(c or 0.0), "unpriced": int(u or 0)} for name, calls, i, a, o, c, u in rows]

    result = {}
    for period in PERIODS:
        by_kind = totals(period, AITokens.kind)
        result[period] = {
            "by_kind": [{**row, "label": LABELS.get(row["name"], row["name"])} for row in by_kind],
            "by_model": totals(period, AITokens.model),
            "total": {key: sum(row[key] for row in by_kind) for key in ("calls", "input", "audio", "output", "cost", "unpriced")},
            "limit": money_limit(period),
        }
    # Average price of one graded training this month (analysis + its transcriptions are counted separately).
    analyses = used(db, "analysis", "month")
    result["per_training"] = result["month"]["total"]["cost"] / analyses if analyses else None
    return result


def summary(db: Session) -> list[dict]:
    """Rows for the review page: used / limit for today and this month."""
    rows = []
    for kind in KINDS:
        row = {"kind": kind, "label": LABELS[kind]}
        for period in PERIODS:
            row[period] = {"used": used(db, kind, period), "limit": limit(kind, period)}
        rows.append(row)
    return rows
