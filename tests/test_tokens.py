"""Token counter, prices and the money limit."""

import asyncio

import pytest

from app import budget, usage
from app.db import SessionLocal
from app.models import AITokens
from app.services import scoring, stt

INTERACTIONS = {"usage": {"input_tokens_by_modality": [{"modality": "text", "tokens": 40},
                                                       {"modality": "audio", "tokens": 960}],
                          "total_input_tokens": 1000, "total_output_tokens": 150, "total_thought_tokens": 50}}
OPENAI = {"choices": [], "usage": {"prompt_tokens": 3000, "completion_tokens": 800, "total_tokens": 3800}}
NATIVE = {"usageMetadata": {"promptTokenCount": 500, "candidatesTokenCount": 20, "thoughtsTokenCount": 30,
                            "promptTokensDetails": [{"modality": "AUDIO", "tokenCount": 400}]}}


def test_extract_all_formats():
    assert usage.extract(INTERACTIONS) == {"input_tokens": 40, "audio_tokens": 960, "output_tokens": 200}
    assert usage.extract(OPENAI) == {"input_tokens": 3000, "audio_tokens": 0, "output_tokens": 800}
    assert usage.extract(NATIVE) == {"input_tokens": 100, "audio_tokens": 400, "output_tokens": 50}
    assert usage.extract({"choices": []}) is None


def test_note_only_inside_collect():
    usage.note("m", OPENAI)  # outside collect(): ignored, no error
    with usage.collect() as calls:
        usage.note("m", OPENAI)
        usage.note("m", {"no": "usage"})
        usage.note("m", None)
        usage.note("m", {"usage": {"prompt_tokens": "bad"}})  # broken data never breaks scoring
    assert calls == [{"model": "m", "input_tokens": 3000, "audio_tokens": 0, "output_tokens": 800}]


def test_prices_and_cost(monkeypatch):
    monkeypatch.setenv("AI_PRICES", "pro=2.00/12.00, flash=0.5/3/1, broken=x/y, half=1")
    table = usage.prices()
    assert table == {"pro": (2.0, 12.0, 2.0), "flash": (0.5, 3.0, 1.0)}
    call = {"model": "flash", "input_tokens": 40, "audio_tokens": 960, "output_tokens": 200}
    assert usage.cost(call, table) == pytest.approx((40 * 0.5 + 960 * 1.0 + 200 * 3.0) / 1e6)
    assert usage.cost({**call, "model": "pro"}, table) == pytest.approx((40 * 2 + 960 * 2 + 200 * 12) / 1e6)
    assert usage.cost({**call, "model": "unknown"}, table) is None


def fake_gemini(monkeypatch):
    """STT and scoring that report usage like real Gemini responses."""
    real_stt, real_score = stt.transcribe_detailed, scoring.score_part

    async def transcribe(audio, content_type):
        usage.note("gemini-transcribe-1", INTERACTIONS)
        usage.note("gemini-3.8-flash", INTERACTIONS)  # listening pass
        return await real_stt(audio, content_type)

    async def score_part(*args, **kwargs):
        usage.note("gemini-3.1-pro-preview", OPENAI)
        return await real_score(*args, **kwargs)

    monkeypatch.setattr(stt, "transcribe_detailed", transcribe)
    monkeypatch.setattr(scoring, "score_part", score_part)


def token_rows(user_id: int) -> list[AITokens]:
    with SessionLocal() as db:
        return db.query(AITokens).filter(AITokens.user_id == user_id).order_by(AITokens.id).all()


def user_id_of(client) -> int:
    from app.models import User
    with SessionLocal() as db:
        return db.query(User).filter(User.email == client.email).one().id


def test_session_tokens_are_saved_with_price(user_client, monkeypatch):
    monkeypatch.setenv("AI_PRICES", "gemini-3.1-pro-preview=2/12, gemini-transcribe-1=1/4/3")
    fake_gemini(monkeypatch)
    questions = user_client.get("/api/session/questions?mode=part&part=1").json()["questions"]
    answers = []
    for q in questions:
        body = user_client.post("/api/session/transcribe", data={"question_id": q["id"], "consent": "true"},
                                files={"audio": ("a.webm", b"x", "audio/webm")}).json()
        answers.append({k: body[k] for k in ("question_id", "transcript", "metrics", "word_timings")})
    assert user_client.post("/api/session/analyze", json={"mode": "part", "part": 1, "answers": answers}).status_code == 200

    rows = token_rows(user_id_of(user_client))
    assert [r.kind for r in rows] == ["stt"] * 8 + ["analysis"]
    stt_row, listen_row, analysis = rows[0], rows[1], rows[-1]
    assert (stt_row.model, stt_row.input_tokens, stt_row.audio_tokens, stt_row.output_tokens) == \
        ("gemini-transcribe-1", 40, 960, 200)
    assert stt_row.cost_usd == pytest.approx((40 * 1 + 960 * 3 + 200 * 4) / 1e6)
    assert listen_row.cost_usd is None  # flash has no price in AI_PRICES: tokens kept, cost unknown
    assert analysis.cost_usd == pytest.approx((3000 * 2 + 800 * 12) / 1e6)


def test_tokens_are_saved_even_if_the_call_fails(user_client, monkeypatch):
    async def broken(audio, content_type):
        usage.note("gemini-transcribe-1", INTERACTIONS)  # Google answered and charged, then parsing failed
        raise stt.STTError("bad response")

    monkeypatch.setattr(stt, "transcribe_detailed", broken)
    question = user_client.get("/api/session/questions?mode=part&part=1").json()["questions"][0]
    r = user_client.post("/api/session/transcribe", data={"question_id": question["id"], "consent": "true"},
                         files={"audio": ("a.webm", b"x", "audio/webm")})
    assert r.json()["pending"]  # the answer goes to the queue …
    assert len(token_rows(user_id_of(user_client))) == 1  # … and the spent tokens are still counted


def test_money_limit_blocks_and_queues(user_client, monkeypatch):
    with SessionLocal() as db:
        spent_today = budget.spent(db, "day")
        monkeypatch.setenv("AI_DAILY_BUDGET_USD", str(spent_today + 0.01))
        assert budget.available(db, "stt")
        db.add(AITokens(kind="analysis", model="x", cost_usd=0.02))
        db.commit()
        assert budget.spent(db, "day") == pytest.approx(spent_today + 0.02)
        assert not budget.available(db, "stt") and not budget.available(db, "analysis")
    question = user_client.get("/api/session/questions?mode=part&part=1").json()["questions"][0]
    r = user_client.post("/api/session/transcribe", data={"question_id": question["id"], "consent": "true"},
                         files={"audio": ("a.webm", b"x", "audio/webm")})
    assert r.json()["pending"] and r.json()["reason"] == "limit"


def test_queue_grading_counts_tokens(user_client, monkeypatch):
    from app import pending
    from tests.test_budget_queue import analyze, block, lift, record_part1

    block(monkeypatch, "stt")
    session_id = analyze(user_client, record_part1(user_client))["session_id"]
    lift(monkeypatch)
    fake_gemini(monkeypatch)
    before = len(token_rows(user_id_of(user_client)))
    asyncio.run(pending.process_queue())
    kinds = [r.kind for r in token_rows(user_id_of(user_client))[before:]]
    assert kinds.count("stt") == 8 and kinds.count("analysis") == 1, (session_id, kinds)


def test_review_page_shows_tokens_and_money(user_client, monkeypatch):
    monkeypatch.setenv("REVIEWER_EMAILS", user_client.email)
    monkeypatch.setenv("AI_PRICES", "gemini-3.1-pro-preview=2/12")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_USD", "25")
    with SessionLocal() as db:
        budget.record_tokens(db, "analysis", [{"model": "gemini-3.1-pro-preview", "input_tokens": 3000,
                                               "audio_tokens": 0, "output_tokens": 800}])
        budget.record_tokens(db, "stt", [{"model": "no-price-model", "input_tokens": 10,
                                          "audio_tokens": 990, "output_tokens": 5}])
        summary = budget.token_summary(db)
    month = summary["month"]
    assert month["limit"] == 25.0 and month["total"]["unpriced"] >= 1
    assert {m["name"] for m in month["by_model"]} >= {"gemini-3.1-pro-preview", "no-price-model"}
    page = user_client.get("/review").text
    assert "Токены и деньги" in page and "из $25.00" in page
    assert "gemini-3.1-pro-preview" in page and "нет цены в AI_PRICES" in page  # no-price-model row


def test_deleting_account_keeps_spending_but_not_the_person(user_client):
    uid = user_id_of(user_client)
    with SessionLocal() as db:
        budget.record_tokens(db, "analysis", [{"model": "m", "input_tokens": 1, "audio_tokens": 0,
                                               "output_tokens": 1}], user_id=uid)
        before = db.query(AITokens).count()
    user_client.post("/profile/delete", data={"confirm_email": user_client.email})
    with SessionLocal() as db:
        assert db.query(AITokens).count() == before
        assert db.query(AITokens).filter(AITokens.user_id == uid).count() == 0


def test_demo_mode_does_not_use_up_limits(user_client, monkeypatch):
    """Without AI_COUNT_MOCK_USAGE a demo training (AI_MOCK=1) is not counted: Gemini was not called."""
    from tests.test_budget_queue import analyze, record_part1, used_now

    monkeypatch.delenv("AI_COUNT_MOCK_USAGE")
    stt_before, analysis_before = used_now("stt"), used_now("analysis")
    result = analyze(user_client, record_part1(user_client))
    assert "band" in result
    assert (used_now("stt"), used_now("analysis")) == (stt_before, analysis_before)
