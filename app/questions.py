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
from collections import defaultdict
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


def session_questions(part: int | None = None) -> list[dict]:
    """Build one realistic Speaking session, or one complete part practice.

    Part 1 and Part 3 use four related questions. Part 2 uses one cue card.
    In a full test, the Part 3 discussion is linked to the selected Part 2 topic.
    """
    if part not in (None, 1, 2, 3):
        raise ValueError("part must be 1, 2, 3 or None")

    def groups_for(number: int) -> dict[str, list[dict]]:
        groups: dict[str, list[dict]] = defaultdict(list)
        for question in QUESTIONS:
            if question["part"] == number:
                groups[question["topic"]].append(question)
        return groups

    def pick_group(number: int, topic: str | None = None) -> list[dict]:
        groups = groups_for(number)
        candidates = [items for name, items in groups.items() if len(items) >= 4 and (topic is None or name == topic)]
        if not candidates:
            candidates = [items for items in groups.values() if len(items) >= 4]
        if not candidates:
            return random.sample([q for q in QUESTIONS if q["part"] == number], k=min(4, len([q for q in QUESTIONS if q["part"] == number])))
        return random.choice(candidates)[:4]

    if part == 1:
        return pick_group(1)
    if part == 2:
        return [random_question(2)]
    if part == 3:
        return pick_group(3)

    part_three_groups = groups_for(3)
    related_cards = [
        question for question in QUESTIONS
        if question["part"] == 2 and len(part_three_groups.get(question["topic"], [])) >= 4
    ]
    part_two = random.choice(related_cards) if related_cards else random_question(2)
    return [*pick_group(1), part_two, *pick_group(3, part_two["topic"])]
