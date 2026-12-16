"""Loads the IELTS Speaking question bank from app/data/questions.json.

Every question is returned as a flat dict:
    {"id", "part", "topic", "text", "bullets", "explain", "source"}
`bullets` and `explain` are filled only for Part 2 cue cards.
Part 3 questions belong to the Part 2 topic they follow.

Ids are built from the question content (part + topic + text), so adding, removing or
reordering questions does not change the ids of the others. Editing a question's text
gives it a new id, which is fine: old attempts keep the original text.
"""

import hashlib
import json
import random
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent / "data" / "questions.json"


def make_id(part: int, topic: str, text: str) -> str:
    digest = hashlib.sha1(f"{part}|{topic}|{text}".encode("utf-8")).hexdigest()[:10]
    return f"p{part}-{digest}"


def _question(part: int, topic: str, text: str, source: str, bullets=None, explain: str = "") -> dict:
    return {
        "id": make_id(part, topic, text),
        "part": part,
        "topic": topic,
        "text": text,
        "bullets": bullets or [],
        "explain": explain,
        "source": source,
    }


def _load() -> list[dict]:
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    questions = []

    for topic in data["part1"]:
        for text in topic["questions"]:
            questions.append(_question(1, topic["topic"], text, topic.get("source", "")))

    for card in data["part2"]:
        source = card.get("source", "")
        questions.append(_question(2, card["topic"], card["cue"], source, card["bullets"], card["explain"]))
        for text in card["part3"]:
            questions.append(_question(3, card["topic"], text, source))

    return questions


QUESTIONS = _load()
QUESTIONS_BY_ID = {q["id"]: q for q in QUESTIONS}


def find_question(question_id: str) -> dict | None:
    return QUESTIONS_BY_ID.get(question_id)


def random_question(part: int | None = None) -> dict:
    pool = [q for q in QUESTIONS if part is None or q["part"] == part]
    return random.choice(pool)
