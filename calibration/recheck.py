"""Recheck cached interview evidence with the application scorer, without using labels in prompts."""

import argparse
import asyncio
import json
from pathlib import Path

from app.services import scoring


INPUTS = [
    Path("evaluation-data/pilot/DvI_0BIelp8.json"),
    Path("evaluation-data/pilot/unK042bE1P0.json"),
    Path("evaluation-data/pilot/62KYznhM0k4.json"),
    Path("evaluation-data/pilot/rZAV7deeWOY.json"),
    Path("evaluation-data/pilot/e85jrzE1U1Y.json"),
    Path("evaluation-data/holdout/YOOTXpGXTrc.json"),
    Path("evaluation-data/holdout/ozMnSZvjoCI.json"),
]


async def run(selected: str | None):
    output = Path("evaluation-data/recheck")
    output.mkdir(parents=True, exist_ok=True)
    for path in INPUTS:
        if selected and path.stem != selected:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        answers = data["answers"]
        result = await scoring.score_part(
            [f"Part {a['part']}: {a['question']}" for a in answers],
            [a["transcript"] for a in answers],
            part=0,
            metrics=[{key: a.get(key) for key in ("audio_observations", "pause_intervals")}
                     for a in answers],
        )
        record = {"id": path.stem, "reference": data["published_overall"], "ai": result}
        (output / path.name).write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        print(path.stem, result["band"], data["published_overall"], result["model"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--case")
    args = parser.parse_args()
    asyncio.run(run(args.case))
