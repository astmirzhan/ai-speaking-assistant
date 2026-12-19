"""IELTS Speaking scoring with an LLM configured in ai_config.

The examiner prompt lives in app/services/prompts/examiner_prompt.md (edit it without touching code).
The model answers in a fixed JSON schema; on invalid JSON we retry once, then try the fallback model.
"""

import hashlib
import asyncio
import json
import math
import re
from statistics import median
from pathlib import Path

import httpx2

from app import usage
from app.services import ai_config as cfg

CRITERIA = (
    "Fluency & Coherence",
    "Lexical Resource",
    "Grammatical Range & Accuracy",
    "Pronunciation",
)
# Keys used in the model's JSON -> names shown on the page
_KEYS = dict(zip(("fluency_coherence", "lexical_resource", "grammar", "pronunciation"), CRITERIA))

PROMPT_FILE = Path(__file__).resolve().parent / "prompts" / "examiner_prompt.md"
AUDIT_FILE = Path(__file__).resolve().parent / "prompts" / "audit_prompt.md"
SEGMENT_FILE = Path(__file__).resolve().parent / "prompts" / "segment_prompt.md"
DISCLAIMER = "Учебная оценка IELTS Speaking. Для оценки произношения используются наблюдения по звучанию записи."


class ScoringError(Exception):
    """Neither the main nor the fallback model returned a valid review."""


async def score(question: str, transcript: str, *, part: int = 1, metrics: dict | None = None) -> dict:
    """Grade `transcript` as an answer to `question`.

    Returns the shape the page renders (app/static/js/app.js):
    {"band": 6.5, "criteria": {<one of CRITERIA>: 0-9 in steps of 0.5}, "feedback": [str, ...]}
    plus "details" (the full review, see prompts/examiner_prompt.md), "model" and "approximate".
    """
    return await score_part([question], [transcript], part=part, metrics=[metrics or {}])


async def score_part(questions: list[str], transcripts: list[str], *, part: int,
                     metrics: list[dict] | None = None) -> dict:
    """Assess all answers in one IELTS part together, as required by the examiner prompt."""
    if not questions or len(questions) != len(transcripts):
        raise ValueError("Questions and transcripts must have the same nonzero length")
    metrics = metrics or [{} for _ in questions]
    if len(metrics) != len(questions):
        metrics = [{} for _ in questions]
    if cfg.AI_MOCK:
        review, model = _mock_review_for_count(len(questions)), "mock"
    else:
        audit_error = None
        try:
            audit = await _ask_audit(transcripts)
        except (ScoringError, httpx2.RequestError, ValueError, KeyError, TypeError, AttributeError) as error:
            audit = None
            audit_error = type(error).__name__
        review, model = await _ask_llm(questions, transcripts, part, metrics, audit)
        review["audit"] = audit
        review["audit_status"] = "complete" if audit else "unavailable"
        if audit_error:
            review["audit_error_type"] = audit_error
        if audit:
            _apply_audit_caps(review, audit)
        _ground_corrections(review, transcripts)
    if not cfg.AI_MOCK and not all(m.get("audio_observations") for m in metrics):
        review["scores"]["pronunciation"] = None
        review["comments"]["pronunciation"] = {
            "comment": "Недостаточно данных о звучании записи.", "borderline": "Оценка недоступна."}
        review["corrections"] = [c for c in review["corrections"] if c["criterion"] != "pronunciation"]
    criteria = {_KEYS[k]: (float(v) if v is not None else None) for k, v in review["scores"].items() if k in _KEYS}
    review["overall"] = overall_band(criteria)
    return {
        "band": review["overall"],
        "criteria": criteria,
        "feedback": _feedback(review),
        "details": review,
        "model": model,
        "prompt_sha256": hashlib.sha256(PROMPT_FILE.read_bytes()).hexdigest(),
        "approximate": model not in (cfg.LLM_MODEL, "mock"),
        "score_spread": review.get("score_spread", {}),
        "score_disagreement": review.get("score_disagreement", False),
        "disclaimer": DISCLAIMER,
    }


def overall_band(criteria: dict[str, float | None]) -> float | None:
    """Mean of the four criteria rounded the IELTS way: .25 rounds up to .5, .75 up to the next band."""
    if any(criteria.get(name) is None for name in CRITERIA):
        return None
    mean = sum(criteria[name] for name in CRITERIA) / len(CRITERIA)
    return math.floor(mean * 2 + 0.5) / 2


def _ground_corrections(review: dict, transcripts: list[str]) -> None:
    """Display corrections only when their quoted words occur in the named answer."""
    def normalized(text):
        return " ".join(re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", text.lower().replace("’", "'")))

    grounded = []
    for correction in review["corrections"]:
        quote = normalized(correction["original"])
        answer = normalized(transcripts[correction["question"] - 1])
        if quote and f" {quote} " in f" {answer} ":
            grounded.append(correction)
    review["unverified_corrections_count"] = len(review["corrections"]) - len(grounded)
    review["corrections"] = grounded


def _sentence_units(transcripts: list[str]) -> list[dict]:
    units = []
    for question, transcript in enumerate(transcripts, 1):
        segments = [part.strip() for part in re.split(r"(?<=[.!?])\s+", transcript) if part.strip()]
        for number, segment in enumerate(segments, 1):
            units.append({"id": f"Q{question}.S{number}", "text": segment})
    return units


async def _segment_raw(client, transcripts: list[str]) -> list[dict]:
    """Segment punctuation-free verbatim STT without allowing the model to edit words."""
    payload = [{"question": i, "text": text} for i, text in enumerate(transcripts, 1)]
    data = _parse_json(await _call(client, cfg.LLM_MODEL,
                                  SEGMENT_FILE.read_text(encoding="utf-8"),
                                  json.dumps(payload, ensure_ascii=False), max_tokens=9000))
    answers = data.get("answers")
    if not isinstance(answers, list) or len(answers) != len(transcripts):
        raise ScoringError("Sentence segmentation omitted an answer")
    units = []
    for question, (answer, original) in enumerate(zip(answers, transcripts), 1):
        spans = answer.get("sentences") if isinstance(answer, dict) else None
        if not isinstance(answer, dict) or answer.get("question") != question or not isinstance(spans, list) or not spans \
                or not all(isinstance(span, str) and span.strip() for span in spans):
            raise ScoringError("Invalid sentence segmentation")
        def words(text):
            return re.findall(r"[a-z0-9]+(?:['’][a-z0-9]+)?", text.casefold())
        if [word for span in spans for word in words(span)] != words(original):
            raise ScoringError("Sentence segmentation changed the verbatim words")
        units.extend({"id": f"Q{question}.S{number}", "text": span.strip()}
                     for number, span in enumerate(spans, 1))
    return units


async def _ask_audit(transcripts: list[str]) -> dict:
    system = AUDIT_FILE.read_text(encoding="utf-8")
    async with httpx2.AsyncClient(timeout=cfg.LLM_TIMEOUT) as client:
        if all(not re.search(r"[.!?]", text) for text in transcripts) and any(
                len(re.findall(r"[a-z']+", text.casefold())) > 20 for text in transcripts):
            units = await _segment_raw(client, transcripts)
        else:
            units = _sentence_units(transcripts)
        user = json.dumps(units, ensure_ascii=False)
        data = _parse_json(await _call(client, cfg.LLM_MODEL, system, user, max_tokens=12000))
    rows = data.get("sentences")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows) or \
            [row.get("id") for row in rows] != [unit["id"] for unit in units]:
        raise ScoringError("Grammar audit omitted or reordered speech units")
    errors = 0
    clean = 0
    complex_count = 0
    unverified_grammar = 0
    for unit, row in zip(units, rows):
        if not isinstance(row.get("errors"), list):
            raise ScoringError("Grammar audit has missing error list")
        grounded_errors = []
        for error in row["errors"]:
            if not isinstance(error, dict) or not error.get("span") or not error.get("rule") \
                    or error["span"].lower().strip("“”‘’\"'., ") not in unit["text"].lower():
                unverified_grammar += 1
                continue
            grounded_errors.append(error)
        row["errors"] = grounded_errors
        errors += len(row["errors"])
        clean += not row["errors"]
        complex_count += bool(row.get("complex"))
    total_words = sum(len(re.findall(r"[a-z']+", t.lower())) for t in transcripts)
    less_common = data.get("less_common") or []
    collocations = data.get("collocation_errors") or []
    if not isinstance(less_common, list) or not isinstance(collocations, list):
        raise ScoringError("Invalid lexical audit")
    def grounded(items):
        return [item for item in items if isinstance(item, dict) and
                type(item.get("question")) is int and 1 <= item["question"] <= len(transcripts)
                and isinstance(item.get("phrase"), str) and
                item["phrase"].casefold() in transcripts[item["question"] - 1].casefold()]
    valid_less_common = grounded(less_common)
    valid_collocations = grounded(collocations)
    return {"sentences": rows, "sentence_count": len(rows), "grammar_error_count": errors,
            "unverified_grammar_count": unverified_grammar,
            "error_free_sentence_ratio": round(clean / len(rows), 3) if rows else None,
            "complex_sentence_count": complex_count, "less_common": valid_less_common,
            "less_common_per_100_words": round(100 * len(valid_less_common) / total_words, 2) if total_words else None,
            "unverified_lexical_count": len(less_common) + len(collocations) -
                                        len(valid_less_common) - len(valid_collocations),
            "collocation_errors": valid_collocations, "collocation_error_count": len(valid_collocations)}


def _apply_audit_caps(review: dict, audit: dict) -> None:
    ratio = audit["error_free_sentence_ratio"]
    if ratio is None or audit["sentence_count"] < 8:
        return
    cap = 5.5 if ratio < .4 else 6.0 if ratio < .6 else 6.5 if ratio < .75 else None
    if cap is not None and review["scores"]["grammar"] > cap:
        review["scores"]["grammar"] = cap
        review["comments"]["grammar"]["comment"] += (
            f" Проверка предложений: {audit['sentence_count']} единиц речи, "
            f"{audit['grammar_error_count']} отмеченных ошибок, "
            f"{ratio:.0%} без ошибок. Верхняя граница оценки {cap:.1f}.")
        review["comments"]["grammar"]["borderline"] = (
            f"Доля безошибочных единиц речи {ratio:.0%} из {audit['sentence_count']}; "
            f"применена верхняя граница {cap:.1f} для тренировочной оценки.")


# ---------- LLM call ----------

def _user_message(questions: list[str], transcripts: list[str], part: int, metrics: list[dict]) -> str:
    answers = []
    for index, (question, transcript, metric) in enumerate(zip(questions, transcripts, metrics), 1):
        answers.append(f"Question {index}: {question}\nAnswer {index} transcript:\n{transcript}\n"
                       f"Answer {index} metrics: {json.dumps(metric, ensure_ascii=False)}")
    total_duration = sum(float(m.get("duration_sec") or 0) for m in metrics)
    total_words = sum(int(m.get("word_count") or 0) for m in metrics)
    total_events = sum(int(m.get("hesitation_events") or 0) for m in metrics)
    whole = {"duration_sec": round(total_duration, 1) if total_duration else None, "word_count": total_words or None,
             "words_per_minute": round(total_words / total_duration * 60, 1) if total_duration else None,
             "hesitation_events": total_events if all("hesitation_events" in m for m in metrics) else None,
             "hesitations_per_minute": round(total_events / total_duration * 60, 1) if total_duration else None,
             "per_answer": metrics}
    scope = f"Part {part}" if part else "Full test, Parts 1–3"
    return (f"Exam scope: {scope}\nNumber of answers: {len(questions)}\n\n"
            + "\n\n".join(answers)
            + f"\n\nWhole part metrics: {json.dumps(whole, ensure_ascii=False)}")


async def _call(client, model: str, system: str, user: str, *, max_tokens: int = 6000) -> str:
    url = f"{cfg.API_BASE}/v1beta/openai/chat/completions"
    headers = {"Authorization": f"Bearer {cfg.LLM_API_KEY}"}
    body = {"model": model, "temperature": 0, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_object"}, "reasoning_effort": "low"}
    r = await client.post(url, headers=headers, json=body)
    if r.status_code == 400:  # the model does not support the extra parameters
        body.pop("response_format")
        body.pop("reasoning_effort")
        r = await client.post(url, headers=headers, json=body)
    if r.status_code >= 400:
        raise ScoringError(f"{model}: HTTP {r.status_code}: {r.text[:300]}")
    data = r.json()
    usage.note(model, data)  # token counter (app/usage.py)
    return data["choices"][0]["message"]["content"]


async def _ask_llm(questions: list[str], transcripts: list[str], part: int,
                   metrics: list[dict], audit: dict | None = None) -> tuple[dict, str]:
    if not cfg.LLM_API_KEY:
        raise ScoringError("LLM_API_KEY is not set")
    system = PROMPT_FILE.read_text(encoding="utf-8")
    user = _user_message(questions, transcripts, part, metrics)
    if audit:
        summary = {key: audit[key] for key in (
            "sentence_count", "grammar_error_count", "error_free_sentence_ratio",
            "complex_sentence_count", "less_common_per_100_words", "collocation_error_count")}
        user += "\n\nVerified transcript audit counts: " + json.dumps(summary)
    errors = []
    models = [cfg.LLM_MODEL] + ([cfg.LLM_FALLBACK_MODEL] if cfg.LLM_FALLBACK_MODEL else [])
    async with httpx2.AsyncClient(timeout=cfg.LLM_TIMEOUT) as client:
        for model in models:
            async def one_review() -> dict:
                last_error = None
                for _ in range(2):
                    try:
                        review = _parse_json(await _call(client, model, system, user))
                        problems = validate(review, n_answers=len(questions))
                        if not problems:
                            return review
                        last_error = "; ".join(problems)[:300]
                    except (ScoringError, httpx2.RequestError, ValueError, KeyError) as error:
                        last_error = f"{type(error).__name__}: {str(error)[:300]}"
                raise ScoringError(last_error or "invalid review")

            try:
                reviews = await asyncio.gather(*(one_review() for _ in range(3)))
                score_keys = tuple(_KEYS)
                samples = {key: [r["scores"][key] for r in reviews] for key in score_keys}
                # Missing audio evidence must leave pronunciation ungraded. A mixed set
                # of null and numeric grades is disagreement, never a numeric median.
                medians = {key: median(values) if all(v is not None for v in values) else None
                           for key, values in samples.items()}
                spread = {key: max(values) - min(values) if medians[key] is not None else None
                          for key, values in samples.items()}
                review = min(reviews, key=lambda item: sum(
                    abs(item["scores"][key] - medians[key])
                    for key in score_keys if medians[key] is not None and item["scores"][key] is not None))
                review["scores"] = medians
                review["score_spread"] = spread
                review["score_disagreement"] = any(
                    (value is not None and value > 0.5) or
                    (value is None and any(v is not None for v in samples[key]))
                    for key, value in spread.items())
                return review, model
            except ScoringError as error:
                errors.append(f"{model}: {error}")
    raise ScoringError(" | ".join(errors))


def _parse_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0) if m else text)


def validate(r: dict, n_answers: int = 1) -> list[str]:
    """Problems with the model's JSON; an empty list means it is valid."""
    errs = []
    sc = r.get("scores")
    if not isinstance(sc, dict):
        return ["no scores"]
    for k in _KEYS:
        v = sc.get(k)
        if not (k == "pronunciation" and v is None) and (type(v) not in (int, float) or not 0 <= v <= 9 or (v * 2) % 1):
            errs.append(f"bad score {k}={v}")
        c = (r.get("comments") or {}).get(k) or {}
        if not c.get("comment") or not c.get("borderline"):
            errs.append(f"{k}: comment and borderline required")

    def q_ok(q):
        return isinstance(q, int) and 1 <= q <= n_answers

    corr = r.get("corrections")
    if not isinstance(corr, list) or len(corr) > 10:
        errs.append("corrections must be a list of up to 10")
    else:
        for i, x in enumerate(corr):
            required = ("original", "corrected", "category", "criterion", "why", "speaking_tip")
            if not isinstance(x, dict) or not all(x.get(f) for f in required) \
                    or x.get("type") not in ("error", "style") \
                    or x.get("criterion") not in _KEYS:
                errs.append(f"corrections[{i}] incomplete")
            if not isinstance(x, dict) or not q_ok(x.get("question")):
                errs.append(f"corrections[{i}] bad question")
    for t in r.get("error_tags") or []:
        if not isinstance(t, dict) or t.get("tag") not in cfg.ALLOWED_TAGS \
                or not (isinstance(t.get("answers"), int) and 1 <= t["answers"] <= n_answers):
            errs.append(f"bad tag {t}")
    per_answer = r.get("per_answer")
    if not isinstance(per_answer, list) or len(per_answer) != n_answers:
        errs.append("per_answer count")
    else:
        for i, answer in enumerate(per_answer, 1):
            if not isinstance(answer, dict) or answer.get("question") != i \
                    or not all(answer.get(key) for key in ("note", "strength", "focus")):
                errs.append(f"per_answer[{i}] incomplete")
    for key in ("strongest_answer", "weakest_answer", "improved_answer"):
        if not q_ok((r.get(key) or {}).get("question")):
            errs.append(f"{key} bad question")
    if not (r.get("improved_answer") or {}).get("text"):
        errs.append("no improved_answer.text")
    mi = r.get("main_issue") or {}
    if not all(mi.get(f) for f in ("issue", "drill", "success_check")):
        errs.append("main_issue incomplete")
    return errs


# ---------- page feedback ----------


def _mock_review_for_count(count: int) -> dict:
    review = _mock_review()
    review["per_answer"] = [
        {"question": i, "note": "Демо-разбор ответа.", "strength": "Ответ понятен.",
         "focus": "Добавьте одну причину или деталь."}
        for i in range(1, count + 1)
    ]
    for key in ("strongest_answer", "weakest_answer", "improved_answer"):
        review[key]["question"] = count if key == "strongest_answer" else 1
    review["corrections"] = [dict(item, question=1) for item in review["corrections"]]
    return review


def _feedback(r: dict) -> list[str]:
    """Short tips for the current result block (one line each, Russian with English examples)."""
    tips = []
    mi = r.get("main_issue") or {}
    if mi.get("issue"):
        tips.append(f"Главное: {mi['issue']}")
    for x in (r.get("corrections") or [])[:3]:
        tips.append(f"«{x['original']}» → «{x['corrected']}»: {x['why']}")
    imp = r.get("improved_answer") or {}
    if imp.get("text"):
        tips.append(f"Как можно сказать: {imp['text']}")
    if mi.get("drill"):
        tips.append(f"Упражнение: {mi['drill']}")
    return tips or ["Ответ разобран."]


def _mock_review() -> dict:
    return {
        "scores": {"fluency_coherence": 6.5, "lexical_resource": 6.0, "grammar": 6.5, "pronunciation": 7.0},
        "overall": 6.5,
        "comments": {k: {"comment": "Демо-режим (AI_MOCK=1).", "borderline": "Демо-режим."} for k in _KEYS},
        "corrections": [{"question": 1, "original": "I really enjoy it",
                         "corrected": "I find it really rewarding", "category": "Точность словаря",
                         "criterion": "lexical_resource", "why": "Исходная фраза верная и понятная. Вариант find it rewarding точнее передаёт положительное впечатление.",
                         "speaking_tip": "Когда говорите о впечатлении, попробуйте назвать конкретное чувство или пользу.",
                         "type": "style", "recurring": False}],
        "error_tags": [],
        "per_answer": [{"question": 1, "note": "Демо-разбор ответа.",
                        "strength": "Ответ понятен.", "focus": "Добавьте одну причину или деталь."}],
        "strongest_answer": {"question": 1, "why": "Демо."},
        "weakest_answer": {"question": 1, "why": "Демо."},
        "improved_answer": {"question": 1, "text": "I'm a student, and I really enjoy computer science.",
                            "optional_development": ""},
        "main_issue": {"issue": "Добавляйте причину или пример к ответу.",
                       "drill": "Ответьте на 3 вопроса: ответ + because + for example.",
                       "success_check": "Каждый ответ длится не меньше 15 секунд."},
        "unclear": [],
    }
