"""Fit four independent linear band mappings using blinded human criterion ratings.

Input JSON: {"cases": [{"id": ..., "split": "train"|"holdout",
"ai": {criterion: band}, "human": {criterion: band}}]}.
Holdout rows are reported, never used in fitting. This file does not deploy a mapping.
"""

import argparse
import json
import math
from pathlib import Path
from statistics import mean

from app.services.scoring import CRITERIA


def rounded_band(value):
    return max(0.0, min(9.0, math.floor(value * 2 + .5) / 2))


def fit(cases):
    ids = [case["id"] for case in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate case ID")
    train = [case for case in cases if case["split"] == "train"]
    holdout = [case for case in cases if case["split"] == "holdout"]
    if len(train) < 8 or len(holdout) < 3 or len(train) + len(holdout) != len(cases):
        raise ValueError("Need at least 8 train and 3 holdout cases with valid split")
    mapping, report = {}, {}
    for criterion in CRITERIA:
        xs = [float(case["ai"][criterion]) for case in train]
        ys = [float(case["human"][criterion]) for case in train]
        if max(xs) - min(xs) < 1 or max(ys) - min(ys) < 1.5:
            raise ValueError(f"Insufficient score range in training set: {criterion}")
        xbar, ybar = mean(xs), mean(ys)
        slope = sum((x - xbar) * (y - ybar) for x, y in zip(xs, ys)) / sum(
            (x - xbar) ** 2 for x in xs)
        if not .5 <= slope <= 2.5:
            raise ValueError(f"Unstable training slope for {criterion}: {slope:.2f}")
        intercept = ybar - slope * xbar
        mapping[criterion] = {"slope": round(slope, 6), "intercept": round(intercept, 6),
                              "training_mean_ai": round(xbar, 3),
                              "training_mean_human": round(ybar, 3),
                              "compression_confirmed": slope > 1}
        def metrics(rows, calibrated):
            diff = []
            for case in rows:
                ai = float(case["ai"][criterion])
                human = float(case["human"][criterion])
                pred = rounded_band(slope * ai + intercept) if calibrated else ai
                diff.append(pred - human)
            return {"n": len(diff), "mae": round(mean(abs(d) for d in diff), 3),
                    "within_half": round(mean(abs(d) <= .5 for d in diff), 3),
                    "bias": round(mean(diff), 3), "max_error": max(abs(d) for d in diff)}
        report[criterion] = {"train_before": metrics(train, False),
                             "train_after": metrics(train, True),
                             "holdout_before": metrics(holdout, False),
                             "holdout_after": metrics(holdout, True)}
    return {"training_ids": [case["id"] for case in train],
            "holdout_ids": [case["id"] for case in holdout],
            "mapping": mapping, "report": report,
            "deployed": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("ratings", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    cases = json.loads(args.ratings.read_text(encoding="utf-8"))["cases"]
    args.output.write_text(json.dumps(fit(cases), ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
