"""Build a balanced, provenance-preserving manifest from the public HF IELTS set."""

import hashlib
import json
import urllib.request
from collections import Counter
from pathlib import Path


REVISION = "cae79703146b17aff59f58b966266b2be9dcaa58"
URL = ("https://huggingface.co/datasets/Amanafif554/Merged-IELTS-Dataset-1/"
       f"resolve/{REVISION}/data/train.jsonl")
GROUPS = ((4, 5.5, 9), (6, 6.5, 8), (7, 7.5, 8), (8, 9, 8))
EXCLUDE = {"DvI_0BIelp8", "unK042bE1P0", "62KYznhM0k4", "rZAV7deeWOY",
           "e85jrzE1U1Y", "YOOTXpGXTrc", "ozMnSZvjoCI"}


def build(rows):
    eligible = [row for row in rows if row.get("band_score_source") == "examiner"
                and row.get("video_id") not in EXCLUDE]
    selected = []
    for low, high, n in GROUPS:
        group = sorted((row for row in eligible if low <= row["band_score"] <= high),
                       key=lambda row: (row["band_score"], row["video_id"]))
        if len(group) < n:
            raise ValueError(f"Need {n} examiner-labelled cases in {low}–{high}; got {len(group)}")
        # Cycle over distinct bands before reusing one band, so the range is represented.
        by_band = {band: [row for row in group if row["band_score"] == band]
                   for band in sorted({row["band_score"] for row in group})}
        picked = []
        while len(picked) < n:
            for band in by_band:
                if by_band[band] and len(picked) < n:
                    picked.append(by_band[band].pop(0))
        selected.extend(picked)
    cases = []
    for i, row in enumerate(selected):
        cases.append({"id": row["video_id"], "video_url": row["youtube_url"],
                      "reference_overall": row["band_score"],
                      "reference_source": row["band_score_source"],
                      "reference_evidence": row["band_score_evidence"],
                      "source_row": row["number"],
                      "transcript_sha256": hashlib.sha256(row["transcription"].encode()).hexdigest(),
                      "split": "holdout" if i % 3 == 0 else "train",
                      "has_audio_in_merged_dataset": False,
                      "has_criterion_bands": False})
    return {"dataset": "Amanafif554/Merged-IELTS-Dataset-1", "revision": REVISION,
            "transcript_url": URL, "selection": "examiner labels only; 33 cases, stratified 4–9",
            "cases": cases, "band_counts": dict(sorted(Counter(
                str(case["reference_overall"]) for case in cases).items()))}


if __name__ == "__main__":
    with urllib.request.urlopen(URL, timeout=60) as response:
        rows = [json.loads(line) for line in response.read().decode("utf-8").splitlines()]
    manifest = build(rows)
    path = Path("calibration/cases.hf.json")
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(manifest['cases'])} cases to {path}")
