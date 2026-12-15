"""Loads the IELTS Speaking question bank from app/data/questions.json.

Every question is returned as a flat dict:
    {"id", "part", "topic", "text", "bullets", "explain", "source"}
`bullets` and `explain` are filled only for Part 2 cue cards.
Part 3 questions belong to the Part 2 topic they follow.
"""

import json
import random
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent / "data" / "questions.json"


def _load() -> list[dict]:
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    questions = []

    for t_i, topic in enumerate(data["part1"]):
        for q_i, text in enumerate(topic["questions"]):
            questions.append({"id": f"p1-{t_i}-{q_i}", "part": 1, "topic": topic["topic"],
                              "text": text, "bullets": [], "explain": "", "source": topic.get("source", "")})

    for c_i, card in enumerate(data["part2"]):
        questions.append({"id": f"p2-{c_i}", "part": 2, "topic": card["topic"],
                          "text": card["cue"], "bullets": card["bullets"], "explain": card["explain"],
                          "source": card.get("source", "")})
        for q_i, text in enumerate(card["part3"]):
            questions.append({"id": f"p3-{c_i}-{q_i}", "part": 3, "topic": card["topic"],
                              "text": text, "bullets": [], "explain": "", "source": card.get("source", "")})

    return questions


QUESTIONS = _load()


def random_question(part: int | None = None) -> dict:
    pool = [q for q in QUESTIONS if part is None or q["part"] == part]
    return random.choice(pool)
