"""Scoring of a finished session; shared by /api/session/analyze and the delayed queue (app/pending.py).

The scoring itself (prompt, models, calibration) is Bektas's code in app/services/scoring.py;
this module only builds the questions, calls it once for the whole attempt and shapes the report.
"""

import re

from app.questions import find_question
from app.services import scoring


def question_prompt(question: dict) -> str:
    if question["part"] == 2 and question.get("bullets"):
        return "\n".join([question["text"], "You should say:",
                          *[f"- {bullet}" for bullet in question["bullets"]],
                          question.get("explain", "")]).strip()
    return question["text"]


def session_prompts(mode: str, questions: list[dict]) -> list[str]:
    prompts = [question_prompt(q) for q in questions]
    if mode == "full":
        prompts = [f"Part {q['part']}: {prompt}" for q, prompt in zip(questions, prompts)]
    return prompts


def correction_timestamp(quote: str, word_timings: list) -> str | None:
    """Find the quoted transcript words in STT timings and format their audio position."""
    def tokens(value: str) -> list[str]:
        return re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", (value or "").lower())

    target = tokens(quote)
    timed_words = [item.model_dump() if hasattr(item, "model_dump") else item for item in word_timings]
    spoken = [tokens(item.get("word", "")) for item in timed_words]
    spoken = [parts[0] if parts else "" for parts in spoken]
    if not target or len(target) > len(spoken):
        return None
    matches = [i for i in range(len(spoken) - len(target) + 1) if spoken[i:i + len(target)] == target]
    if len(matches) != 1:
        return None
    start = matches[0]
    first = timed_words[start].get("start")
    last = timed_words[start + len(target) - 1].get("end")
    if first is None or last is None:
        return None

    def fmt(seconds: float) -> str:
        seconds = max(0, int(float(seconds)))
        return f"{seconds // 60:02d}:{seconds % 60:02d}"
    left, right = fmt(first), fmt(last)
    return left if left == right else f"{left}–{right}"


async def score_session(mode: str, part: int | None, answers: list[dict]) -> tuple[dict, list[str]]:
    """answers: [{question_id, transcript, metrics, word_timings}] in session order.

    Returns (report, weak-spot tags). Raises scoring.ScoringError if the AI could not score it.
    """
    questions = [find_question(a["question_id"]) for a in answers]
    prompts = session_prompts(mode, questions)
    result = await scoring.score_part(prompts, [a["transcript"].strip() for a in answers],
                                      part=part or 0, metrics=[a.get("metrics") or {} for a in answers])
    for correction in result["details"].get("corrections", []):
        index = correction.get("question", 0) - 1
        if 0 <= index < len(answers):
            correction["timestamp"] = correction_timestamp(correction.get("original", ""),
                                                           answers[index].get("word_timings") or [])
    review = {"part": part, **result}
    criteria = result["criteria"]
    mean_score = sum(criteria.values()) / len(criteria) if result["band"] is not None else None
    report = {
        "mode": mode,
        "part": part,
        "answer_count": len(answers),
        "band": result["band"],
        "mean_score": mean_score,
        "criteria": criteria,
        "feedback": result["feedback"],
        "answers": [{"question_id": a["question_id"], "part": q["part"], "question": prompt,
                     "transcript": a["transcript"].strip(), "metrics": a.get("metrics") or {}}
                    for a, q, prompt in zip(answers, questions, prompts)],
        "parts": [review],
        "disclaimer": scoring.DISCLAIMER,
    }
    tags = sorted({t.get("tag") for t in result["details"].get("error_tags", [])
                   if isinstance(t, dict) and t.get("tag")})
    return report, tags
