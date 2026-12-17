"""Run from the repo root: python -m evaluation.pilot"""
import argparse
import asyncio
import json
from pathlib import Path
from statistics import mean

from app.services import scoring, ai_config
from evaluation.youtube import interview


SOURCES = [("DvI_0BIelp8", 733, 8), ("unK042bE1P0", 690, 5.5), ("62KYznhM0k4", 731, 7)]
CHECK = [("rZAV7deeWOY", 771, 6), ("e85jrzE1U1Y", 676, 7.5)]


def report():
    folder = Path("evaluation-data/pilot")
    folder.mkdir(parents=True, exist_ok=True)
    lines = ["# Сравнение полных интервью IELTS English Academy", "",
             "Каждая строка относится к одной попытке. Балл канала относится ко всему интервью. "
             "Оценки четырёх критериев в таблице выставила модель.", "",
             "| Ролик | Выборка | Канал | AI | Беглость | Лексика | Грамматика | Произношение |",
             "|---|---|---:|---:|---:|---:|---:|---:|"]
    errors = {"Первые записи": [], "Отложенные записи": []}
    for group, sources in zip(errors, (SOURCES, CHECK)):
        for video, end, published in sources:
            link = f"[Интервью до {end // 60}:{end % 60:02d}](https://www.youtube.com/watch?v={video})"
            path = folder / f"{video}.json"
            if path.exists():
                result = json.loads(path.read_text(encoding="utf-8"))["ai"]
                values = [result["band"], *[result["criteria"][key] for key in scoring.CRITERIA]]
                if result["band"] is not None:
                    errors[group].append(result["band"] - published)
            else:
                values = [None] * 5
            cells = [link, group, str(published)] + ["—" if v is None else f"{v:.1f}" for v in values]
            lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    for label, ds in [*errors.items(), ("Все записи", sum(errors.values(), []))]:
        if ds:
            lines.append(f"- {label} (n={len(ds)}). Средняя абсолютная ошибка {mean(map(abs,ds)):.2f}, "
                         f"смещение AI {mean(ds):+.2f}, в пределах ±0.5 — {sum(abs(d)<=.5 for d in ds)}/{len(ds)}.")
    lines.extend(["", "Вход оценщика включает машинную расшифровку, паузы и наблюдения по звучанию "
                  "из фрагмента до разбора преподавателя. Независимая проверка расшифровок и четыре "
                  "балла двух преподавателей для этих интервью отсутствуют."])
    (folder / "comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


async def run(selected):
    if ai_config.AI_MOCK or not ai_config.LLM_API_KEY:
        raise RuntimeError("Live model required")
    folder = Path("evaluation-data/pilot")
    folder.mkdir(parents=True, exist_ok=True)
    for video, end, published in SOURCES + CHECK:
        if selected and video != selected:
            continue
        try:
            answers = await interview(video, end)
            if sorted(set(a["part"] for a in answers)) != [1, 2, 3]:
                raise ValueError("Incomplete parts")
            result = await scoring.score_part(
                [f"Part {a['part']}: {a['question']}" for a in answers],
                [a["transcript"] for a in answers], part=0,
                metrics=[{k: a.get(k) for k in ("audio_observations", "pause_intervals")} for a in answers])
            (folder / f"{video}.json").write_text(json.dumps({
                "end_seconds": end, "published_overall": published, "answers": answers, "ai": result,
                "split": "check" if (video, end, published) in CHECK else "calibration"
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            print(video, result["band"], published, flush=True)
        except Exception as exc:
            print(video, str(exc)[:180], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--video", choices=[s[0] for s in SOURCES + CHECK])
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    if not args.report_only:
        asyncio.run(run(args.video))
    report()
