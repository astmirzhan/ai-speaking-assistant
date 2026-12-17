"""Prepare blind review packets and summarize independent ratings of complete sessions."""
import argparse
import asyncio
import base64
import hashlib
import html
import json
import re
import tempfile
from pathlib import Path
from statistics import mean

from app.services import ai_config, scoring
from app.services.scoring import CRITERIA, overall_band

ROOT = Path("evaluation-data/sessions")
EXTENSIONS = {"audio/webm": "webm", "audio/mp4": "mp4", "audio/ogg": "ogg", "audio/wav": "wav"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def prepare(source, candidate, split):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,50}", candidate):
        raise ValueError("Use an anonymous candidate ID")
    bundle = read(source)
    answers, report = bundle["answers"], bundle["report"]
    if [a["part"] for a in answers] != [1,1,1,1,2,3,3,3,3] or report["mode"] != "full":
        raise ValueError("A complete session export is required")
    if report["parts"][0]["model"] == "mock":
        raise ValueError("A real model review is required")
    ROOT.mkdir(parents=True, exist_ok=True)
    target = ROOT / candidate
    if target.exists():
        raise ValueError("Candidate already assigned")
    with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
        stage = Path(temporary) / candidate
        blind = stage / "material"
        blind.mkdir(parents=True)
        transcript = []
        digest = hashlib.sha256()
        for i, (a, reviewed) in enumerate(zip(answers, report["answers"], strict=True), 1):
            if any(a[k] != reviewed[k] for k in ("question_id", "part", "question", "transcript")):
                raise ValueError("Report and recording manifest differ")
            header, data = a["audio"].split(",", 1)
            mime = header.removeprefix("data:").split(";")[0]
            audio = base64.b64decode(data, validate=True)
            if not audio or mime not in EXTENSIONS:
                raise ValueError("Invalid audio")
            name = f"{i:02d}.{EXTENSIONS[mime]}"
            (blind / name).write_bytes(audio)
            digest.update(hashlib.sha256(audio).digest())
            digest.update(a["question"].encode())
            transcript.append({"clip": name, "part": a["part"], "question": a["question"],
                               "transcript": a["transcript"], "verified": False})
        write(blind / "questions.json", [{"clip": a["clip"], "question": a["question"]} for a in transcript])
        write(stage / "verified-transcript.json", transcript)
        material = digest.hexdigest()
        for other in ROOT.glob("*/ai.json"):
            if read(other)["material"] == material:
                raise ValueError("Duplicate recording")
        write(stage / "ai.json", {"split": split, "material": material, "report": report})
        for tag in ("rater1", "rater2", "adjudication"):
            write(stage / f"{tag}.json", {"material": material, "rater": "", "criteria": {
                k: {"band": None, "evidence": "", "borderline": ""} for k in CRITERIA}})
        stage.rename(target)
    print(target)


def rating(path, material):
    sheet = read(path)
    if sheet["material"] != material or not sheet["rater"].strip():
        raise ValueError(f"Missing reviewer or incorrect material in {path.name}")
    for k in CRITERIA:
        row = sheet["criteria"][k]
        v = row["band"]
        if (type(v) not in (int, float) or not 0 <= v <= 9 or v * 2 % 1
                or not row["evidence"].strip() or not row["borderline"].strip()):
            raise ValueError(f"Incomplete {k} in {path.name}")
    return sheet


async def rescore(split):
    """Re-evaluate the same app evidence with the current prompt, preserving the original review."""
    if ai_config.AI_MOCK or not ai_config.LLM_API_KEY:
        raise ValueError("Live model required")
    for path in sorted(ROOT.glob("*/ai.json")):
        case = read(path)
        if case["split"] != split:
            continue
        answers = case["report"]["answers"]
        result = await scoring.score_part([a["question"] for a in answers], [a["transcript"] for a in answers],
                                          metrics=[a["metrics"] for a in answers], part=0)
        output = path.parent / "rescore.json"
        write(output, {"material": case["material"], "review": result})
        print(output)


def summarize(split, rescored=False):
    errors = {k: [] for k in (*CRITERIA, "Overall")}
    human_gaps = {k: [] for k in errors}
    cases, pending = {}, {}
    for path in sorted(ROOT.glob("*/ai.json")):
        folder = path.parent
        case = read(path)
        if case["split"] != split:
            continue
        try:
            verified = read(folder / "verified-transcript.json")
            if len(verified) != 9 or not all(x["verified"] is True and x["transcript"].strip() for x in verified):
                raise ValueError("Transcript awaiting verification")
            manifest = read(folder / "material" / "questions.json")
            digest = hashlib.sha256()
            edits = []
            for item, clip, answer in zip(verified, manifest, case["report"]["answers"], strict=True):
                if item["clip"] != clip["clip"] or item["question"] != clip["question"]:
                    raise ValueError("Verified transcript does not match the question sequence")
                audio = (folder / "material" / clip["clip"]).read_bytes()
                digest.update(hashlib.sha256(audio).digest())
                digest.update(clip["question"].encode())
                if item["transcript"] != answer["transcript"]:
                    edits.append({"clip": item["clip"], "asr": answer["transcript"], "verified": item["transcript"]})
            if digest.hexdigest() != case["material"]:
                raise ValueError("Audio or questions changed after preparation")
            sheets = [rating(folder / f"rater{i}.json", case["material"]) for i in (1, 2)]
            if sheets[0]["rater"].strip().casefold() == sheets[1]["rater"].strip().casefold():
                raise ValueError("Two independent reviewers required")
            first, second = [{k: s["criteria"][k]["band"] for k in CRITERIA} for s in sheets]
            reference = dict(first)
            decision = None
            if first != second:
                decision = rating(folder / "adjudication.json", case["material"])
                for k in CRITERIA:
                    if first[k] != second[k]:
                        reference[k] = decision["criteria"][k]["band"]
            review = case["report"]["parts"][0]
            if rescored:
                new = read(folder / "rescore.json")
                if new["material"] != case["material"]:
                    raise ValueError("Recording differs from rescored material")
                review = new["review"]
            ai = dict(review["criteria"], Overall=review["band"])
            for scores in (first, second, reference):
                scores["Overall"] = overall_band(scores)
            cases[folder.name] = {"ai": ai, "model": review["model"], "reference": reference,
                                  "prompt_sha256": review.get("prompt_sha256"),
                                  "transcription_changes": edits,
                                  "rater1": sheets[0], "rater2": sheets[1], "adjudication": decision,
                                  "ai_evidence": review["details"]["comments"]}
            for k in errors:
                human_gaps[k].append(abs(first[k] - second[k]))
                if ai[k] is not None:
                    errors[k].append(ai[k] - reference[k])
        except (ValueError, KeyError, OSError) as exc:
            pending[folder.name] = str(exc)
    metrics = {k: {"n": len(ds), "missing_ai": len(cases) - len(ds),
                   "MAE": mean(map(abs, ds)) if ds else None,
                   "within_half": mean(abs(d) <= .5 for d in ds) if ds else None,
                   "bias_ai_minus_human": mean(ds) if ds else None,
                   "human_MAE": mean(human_gaps[k]) if cases else None} for k, ds in errors.items()}
    ROOT.mkdir(parents=True, exist_ok=True)
    suffix = "-rescored" if rescored else ""
    output = ROOT / f"comparison-{split}{suffix}.json"
    write(output, {"split": split, "metrics": metrics, "cases": cases, "pending": pending})
    table_path = output.with_suffix(".html")
    rows = ["<!doctype html><meta charset=utf-8><html lang=ru><title>Сверка Speaking</title>",
            "<style>body{font:16px system-ui;margin:2rem}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:.5rem;text-align:left}td{vertical-align:top}</style>",
            f"<h1>Сверка Speaking · {split}</h1>"]

    def table(headers, data):
        def cell(v):
            return html.escape(str(round(v, 3) if isinstance(v, float) else v if v is not None else "—"))
        rows.append("<table><tr>" + "".join(f"<th>{cell(h)}</th>" for h in headers) + "</tr>")
        for values in data:
            rows.append("<tr>" + "".join(f"<td>{cell(v)}</td>" for v in values) + "</tr>")
        rows.append("</table>")

    table(["Критерий", "Пар оценок", "Пропуски AI", "Средняя ошибка по модулю", "Доля в ±0.5",
           "Смещение AI", "Расхождение преподавателей"],
          ([key, *values.values()] for key, values in metrics.items()))
    keys = ("fluency_coherence", "lexical_resource", "grammar", "pronunciation")
    for candidate, result in cases.items():
        rows.append(f"<h2>{html.escape(candidate)}</h2>")
        lines = []
        for key, criterion in zip(keys, CRITERIA):
            left, right = [result[r]["criteria"][criterion] for r in ("rater1", "rater2")]
            ai_note = result["ai_evidence"][key]
            lines.append([criterion, result["ai"][criterion], left["band"], right["band"],
                          result["reference"][criterion], ai_note["comment"] + " " + ai_note["borderline"],
                          left["evidence"] + " " + left["borderline"], right["evidence"] + " " + right["borderline"]])
        lines.append(["Overall", result["ai"]["Overall"],
                      *[overall_band({k: result[r]["criteria"][k]["band"] for k in CRITERIA})
                        for r in ("rater1", "rater2")], result["reference"]["Overall"], "", "", ""])
        table(["Критерий", "AI", "Преп. 1", "Преп. 2", "Согласовано", "Разбор AI",
               "Обоснование 1", "Обоснование 2"], lines)
        if result["transcription_changes"]:
            rows.append("<h3>Исправления распознавания</h3>")
            table(["Запись", "Что получил AI", "Проверено по записи"],
                  (e.values() for e in result["transcription_changes"]))
    if pending:
        rows.append("<h2>Ожидают сверки</h2>")
        table(["Кандидат", "Причина"], pending.items())
    table_path.write_text("\n".join(rows), encoding="utf-8")
    print(f"{output}: {len(cases)} rated, {len(pending)} pending")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    create = sub.add_parser("prepare")
    create.add_argument("export", type=Path)
    create.add_argument("candidate")
    report = sub.add_parser("report")
    report.add_argument("--rescored", action="store_true")
    for cmd in (create, report, sub.add_parser("rescore")):
        cmd.add_argument("split", choices=("calibration", "holdout"))
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.export, args.candidate, args.split)
    elif args.action == "rescore":
        asyncio.run(rescore(args.split))
    else:
        summarize(args.split, args.rescored)
