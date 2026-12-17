"""Render the seven saved-video before/after comparison from frozen run files."""

import json
from pathlib import Path
from statistics import mean


ROOT = Path("evaluation-data")
CASES = ("DvI_0BIelp8", "unK042bE1P0", "62KYznhM0k4", "rZAV7deeWOY",
         "e85jrzE1U1Y", "YOOTXpGXTrc", "ozMnSZvjoCI")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def group(score):
    if score <= 5.5:
        return "4–5.5"
    if score <= 6.5:
        return "6–6.5"
    if score <= 7.5:
        return "7–7.5"
    return "8–9"


def stats(rows, key):
    diffs = [row[key] - row["reference"] for row in rows]
    return (f"MAE {mean(abs(d) for d in diffs):.2f}; ±0.5: "
            f"{sum(abs(d) <= .5 for d in diffs)}/{len(diffs)}; "
            f"max {max(abs(d) for d in diffs):.1f}; bias {mean(diffs):+.2f}")


def render():
    rows = []
    for case in CASES:
        folder = "current-pilot" if case in CASES[:5] else "current-holdout"
        old = read(ROOT / folder / f"{case}-1.json")
        new = read(ROOT / "recheck" / f"{case}.json")
        rows.append({"id": case, "reference": old["reference"], "old": old["band"],
                     "new": new["ai"]["band"],
                     "spread": max(new["ai"].get("score_spread", {}).values(), default=0),
                     "model": new["ai"]["model"],
                     "audit": new["ai"]["details"].get("audit") is not None,
                     "prompt": new["ai"]["prompt_sha256"]})
    if len({row["prompt"] for row in rows}) != 1:
        raise ValueError("Prompt changed during evaluation")
    lines = ["# Повторная проверка сохранённых интервью", "",
             f"Модель: `{rows[0]['model']}`. SHA-256 промпта: `{rows[0]['prompt']}`. "
             "Эталон — опубликованный общий балл канала; четыре человеческих балла отсутствуют.", "",
             "| Интервью | Канал | До | После | Разница после | Разброс критерия в 3 запусках | Аудит |",
             "|---|---:|---:|---:|---:|---:|---|"]
    for row in rows:
        lines.append(f"| [{row['id']}](https://www.youtube.com/watch?v={row['id']}) | "
                     f"{row['reference']:.1f} | {row['old']:.1f} | {row['new']:.1f} | "
                     f"{row['new'] - row['reference']:+.1f} | {row['spread']:.1f} | "
                     f"{'да' if row['audit'] else 'нет'} |")
    lines += ["", f"До: {stats(rows, 'old')}.", f"После: {stats(rows, 'new')}.", "",
              "Цели: MAE ≤0.45 — **не достигнута**; max ≤1.0 — достигнута; "
              "смещение каждой группы в пределах ±0.3 — **не достигнуто**. "
              "Три прогона дали максимальный разброс отдельного критерия 0.5 балла. "
              "Размер групп 1–2 интервью, поэтому оценки смещения нестабильны.", "",
              "## Смещение по группам эталонного балла", "",
              "| Группа | n | Смещение до | Смещение после |", "|---|---:|---:|---:|"]
    for label in ("4–5.5", "6–6.5", "7–7.5", "8–9"):
        subset = [row for row in rows if group(row["reference"]) == label]
        if subset:
            before = mean(row["old"] - row["reference"] for row in subset)
            after = mean(row["new"] - row["reference"] for row in subset)
            lines.append(f"| {label} | {len(subset)} | {before:+.2f} | {after:+.2f} |")
    lines += ["", "Все семь проверок используют сохранённые машинные транскрипты и текстовые "
              "наблюдения о записи. У этих файлов нет временных меток каждого слова; новые "
              "показатели темпа и пауз проверить на них нельзя. Полные аудио и независимые "
              "оценки двух преподавателей по критериям отсутствуют. HF-реестр содержит "
              "33 дополнительных случая с общими баллами экзаменатора, но объединённый "
              "HF-набор не содержит аудио; эти случаи пока не входят в таблицу точности.", ""]
    target = Path("calibration/reports/before_after.md")
    target.write_text("\n".join(lines), encoding="utf-8")
    return target


if __name__ == "__main__":
    print(render())
