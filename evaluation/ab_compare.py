"""Compare frozen prompts on identical cached inputs, without exposing reference bands."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from statistics import mean

import httpx2

from app.services import scoring, ai_config as cfg
from evaluation.youtube import interview

NEW_CASES = [("YOOTXpGXTrc", 727, 6.5), ("ozMnSZvjoCI", 797, 8.5)]


async def prepare():
    root = Path("evaluation-data/holdout")
    root.mkdir(parents=True, exist_ok=True)
    for video, end, reference in NEW_CASES:
        path = root / f"{video}.json"
        if not path.exists():
            answers = await interview(video, end)
            if {a["part"] for a in answers} != {1, 2, 3}:
                raise ValueError("Incomplete parts")
            path.write_text(json.dumps({"answers": answers, "published_overall": reference,
                                        "end_seconds": end}, ensure_ascii=False, indent=2), encoding="utf-8")
        print("Prepared", video, flush=True)


async def evaluate(prompt, inputs, output, repeats, careful=False):
    if cfg.AI_MOCK or not cfg.LLM_API_KEY:
        raise ValueError("Live model required")
    output.mkdir(parents=True, exist_ok=False)
    system = prompt.read_text(encoding="utf-8")
    (output / "prompt.md").write_text(system, encoding="utf-8")
    gate = asyncio.Semaphore(2)

    async def case(path, repeat):
        data = json.loads(path.read_text(encoding="utf-8"))
        answers = data["answers"]
        metrics = [{k: a.get(k) for k in ("audio_observations", "pause_intervals")} for a in answers]
        user = scoring._user_message(
            [f"Part {a['part']}: {a['question']}" for a in answers],
            [a["transcript"] for a in answers], 0, metrics)
        record = {"id": path.stem, "repeat": repeat, "reference": data["published_overall"],
                  "input_sha256": hashlib.sha256(user.encode()).hexdigest(),
                  "prompt_sha256": hashlib.sha256(system.encode()).hexdigest(), "model": cfg.LLM_MODEL,
                  "reasoning_effort": "medium" if careful else "low", "temperature": 0 if careful else .2}
        async with gate, httpx2.AsyncClient(timeout=180) as client:
            try:
                if careful:
                    response = await client.post(
                        f"{cfg.API_BASE}/v1beta/openai/chat/completions",
                        headers={"Authorization": f"Bearer {cfg.LLM_API_KEY}"},
                        json={"model": cfg.LLM_MODEL, "temperature": 0, "max_tokens": 9000,
                              "reasoning_effort": "medium", "response_format": {"type": "json_object"},
                              "messages": [{"role": "system", "content": system},
                                           {"role": "user", "content": user}]})
                    response.raise_for_status()
                    text = response.json()["choices"][0]["message"]["content"]
                else:
                    text = await scoring._call(client, cfg.LLM_MODEL, system, user)
                review = scoring._parse_json(text)
                problems = scoring.validate(review, len(answers))
                if problems:
                    raise ValueError("; ".join(problems))
                if not all(m.get("audio_observations") for m in metrics):
                    review["scores"]["pronunciation"] = None
                criteria = {scoring._KEYS[k]: v for k, v in review["scores"].items() if k in scoring._KEYS}
                record.update(band=scoring.overall_band(criteria), review=review)
            except Exception as exc:
                record["error"] = type(exc).__name__ + ": " + str(exc)[:160]
        (output / f"{path.stem}-{repeat}.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        print(record["id"], repeat, record.get("band"), record.get("error", ""), flush=True)
        return record

    records = await asyncio.gather(*(case(path, repeat) for path in sorted(inputs.glob("*.json"))
                                     for repeat in range(1, repeats + 1)))
    valid = [r for r in records if r.get("band") is not None]
    differences = [r["band"] - r["reference"] for r in valid]
    summary = {"completed": len(valid), "total": len(records),
               "MAE": mean(map(abs, differences)) if differences else None,
               "within_half": mean(abs(d) <= .5 for d in differences) if differences else None,
               "bias": mean(differences) if differences else None}
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--prompt", type=Path)
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--careful", action="store_true")
    parser.add_argument("--model")
    args = parser.parse_args()
    if args.model:
        cfg.LLM_MODEL = args.model
    if args.prepare:
        asyncio.run(prepare())
    elif all((args.prompt, args.inputs, args.output)):
        asyncio.run(evaluate(args.prompt, args.inputs, args.output, args.repeats, args.careful))
    else:
        parser.error("Provide --prepare or --prompt, --inputs and --output")
