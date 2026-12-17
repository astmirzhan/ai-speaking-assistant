"""Speech-to-text and scoring without network calls."""

import json

import pytest

from app import main
from app.services import ai_config, scoring, stt
from app.services.scoring import CRITERIA, overall_band, validate
from app.questions import random_question

WEBM = ("answer.webm", b"fake-audio-bytes", "audio/webm;codecs=opus")


def words_with(durations):
    out, t = [], 0.0
    for i, d in enumerate(durations):
        out.append({"word": f"w{i}", "start": t, "end": t + d})
        t += d + 0.05
    return out


def test_speech_metrics_finds_glued_fillers():
    # 20 words, one word stretched by an «uhm» (2.6 s); the last word is stretched by silence -> ignored
    durs = [0.3] * 20
    durs[5] = 2.6
    durs[-1] = 3.0
    m = stt.speech_metrics({"text": " ".join(f"w{i}" for i in range(20)), "words": words_with(durs),
                            "duration": 15})
    assert m["stretched_words"] == 1 and m["word_count"] == 20 and m["hesitation_events"] == 1


def good_review(**over):
    r = scoring._mock_review()
    r.update(over)
    return r


def test_validate_accepts_good_and_rejects_bad():
    assert validate(good_review()) == []
    assert validate(good_review(error_tags=[{"tag": "fillers", "answers": 0}]))
    bad = good_review()
    bad["scores"] = dict(bad["scores"], grammar=6.3)
    assert validate(bad)


async def run_score(monkeypatch, replies):
    """Pretend to be the LLM: answers come from `replies` in order."""
    calls = []

    async def fake_call(client, model, system, user, **kwargs):
        calls.append(model)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(ai_config, "AI_MOCK", False)
    monkeypatch.setattr(ai_config, "LLM_API_KEY", "test")
    monkeypatch.setattr(scoring, "_call", fake_call)
    async def no_audit(transcripts):
        return None
    monkeypatch.setattr(scoring, "_ask_audit", no_audit)
    metrics = {"duration_sec": 2.6, "word_count": 3, "hesitations_per_minute": 0}
    return await scoring.score("Do you often cook?", "No, not really.", part=1, metrics=metrics), calls


@pytest.mark.anyio
async def test_score_maps_review_to_page_shape(monkeypatch):
    result, calls = await run_score(monkeypatch, [json.dumps(good_review())] * 3)
    assert set(result["criteria"]) == set(CRITERIA)
    assert result["band"] == overall_band(result["criteria"])
    assert result["feedback"] and result["model"] == ai_config.LLM_MODEL and not result["approximate"]
    assert result["criteria"]["Pronunciation"] is None and result["band"] is None
    assert not result["details"]["error_tags"]


@pytest.mark.anyio
async def test_three_reviews_with_missing_pronunciation_stay_ungraded(monkeypatch):
    review = good_review()
    review["scores"]["pronunciation"] = None
    result, _ = await run_score(monkeypatch, [json.dumps(review)] * 3)
    assert result["criteria"]["Pronunciation"] is None
    assert result["band"] is None
    assert result["score_spread"]["pronunciation"] is None
    assert result["score_disagreement"] is False


@pytest.mark.anyio
async def test_mixed_pronunciation_availability_flags_disagreement(monkeypatch):
    graded = good_review()
    ungraded = good_review()
    ungraded["scores"]["pronunciation"] = None
    result, _ = await run_score(monkeypatch, [json.dumps(x) for x in (graded, ungraded, ungraded)])
    assert result["criteria"]["Pronunciation"] is None
    assert result["score_disagreement"] is True


@pytest.mark.anyio
async def test_score_retries_then_uses_fallback(monkeypatch):
    result, calls = await run_score(monkeypatch, ["{oops"] * 6 + [json.dumps(good_review())] * 3)
    assert calls == [ai_config.LLM_MODEL] * 6 + [ai_config.LLM_FALLBACK_MODEL] * 3
    assert result["approximate"]


@pytest.mark.anyio
async def test_score_raises_when_all_models_fail(monkeypatch):
    with pytest.raises(scoring.ScoringError):
        await run_score(monkeypatch, [scoring.ScoringError("HTTP 500")] * 12)


def test_analyze_shows_friendly_error_when_ai_fails(user_client, monkeypatch):
    async def broken(audio, content_type):
        raise stt.STTError("HTTP 503")

    monkeypatch.setattr(stt, "transcribe_detailed", broken)
    q = random_question(1)
    r = user_client.post("/api/analyze", data={"question_id": q["id"], "consent": "true"}, files={"audio": WEBM})
    assert r.status_code == 502


def test_part2_cue_card_goes_with_bullets():
    q = random_question(2)
    text = main.question_prompt(q)
    assert q["text"] in text and all(b in text for b in q["bullets"])
