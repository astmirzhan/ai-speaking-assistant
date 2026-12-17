"""Checks for measurable speech evidence and leakage-safe fitting."""

import copy
import json
from pathlib import Path

import pytest

from app.services import scoring, stt
from app.services.scoring import CRITERIA
from calibration.fit import fit
from calibration.import_hf import EXCLUDE


def test_raw_word_text_precedes_punctuated_display_text():
    parsed = stt._parse({"output_text": "I went home.", "steps": [{"content": [{"annotations": [
        {"type": "word_info", "text": "I", "start_offset": "0s", "end_offset": "0.2s"},
        {"type": "word_info", "text": "I", "start_offset": "0.3s", "end_offset": "0.5s"},
        {"type": "word_info", "text": "went", "start_offset": "1.8s", "end_offset": "2s"},
        {"type": "word_info", "text": "home", "start_offset": "4.3s", "end_offset": "4.5s"},
    ]}]}]})
    assert parsed["text"] == "I I went home"
    assert parsed["display_text"] == "I went home."
    metrics = stt.speech_metrics(parsed)
    assert metrics["pause_count_gt_1s"] == 2
    assert metrics["pause_count_gt_2s"] == 1
    assert metrics["mean_run_words"] == 1.3


def test_grammar_cap_uses_audited_ratio():
    review = copy.deepcopy(scoring._mock_review())
    review["scores"]["grammar"] = 7.0
    scoring._apply_audit_caps(review, {"sentence_count": 10, "grammar_error_count": 6,
                                       "error_free_sentence_ratio": .4})
    assert review["scores"]["grammar"] == 6.0
    assert "40%" in review["comments"]["grammar"]["comment"]


def test_criterion_fit_uses_train_only_and_reports_holdout():
    cases = []
    for index, ai in enumerate((5, 5.5, 6, 6.5, 7, 7.5, 8, 8.5, 5.5, 8, 6.5)):
        human = 6.5 + 1.25 * (ai - 6.5)
        cases.append({"id": str(index), "split": "train" if index < 8 else "holdout",
                      "ai": {name: ai for name in CRITERIA},
                      "human": {name: human for name in CRITERIA}})
    result = fit(cases)
    assert result["mapping"][CRITERIA[0]]["slope"] == 1.25
    assert result["mapping"][CRITERIA[0]]["compression_confirmed"] is True
    assert result["report"][CRITERIA[0]]["holdout_after"]["mae"] <= result[
        "report"][CRITERIA[0]]["holdout_before"]["mae"]
    assert not result["deployed"]
    with pytest.raises(ValueError, match="Duplicate"):
        fit(cases + [cases[0]])


def test_hf_manifest_has_balanced_examiner_cases_without_overlap():
    data = json.loads(Path("calibration/cases.hf.json").read_text(encoding="utf-8"))
    cases = data["cases"]
    assert len(cases) == 33
    assert len({case["id"] for case in cases}) == 33
    assert not {case["id"] for case in cases} & EXCLUDE
    assert all(case["reference_source"] == "examiner" and
               case["has_criterion_bands"] is False for case in cases)
    groups = [sum(low <= case["reference_overall"] <= high for case in cases)
              for low, high in ((4, 5.5), (6, 6.5), (7, 7.5), (8, 9))]
    assert groups == [9, 8, 8, 8]


@pytest.mark.anyio
async def test_raw_segmentation_preserves_every_word(monkeypatch):
    async def fake_call(*args, **kwargs):
        return json.dumps({"answers": [{"question": 1,
                                        "sentences": ["I I uh tried", "but I stopped"]}]})
    monkeypatch.setattr(scoring, "_call", fake_call)
    units = await scoring._segment_raw(None, ["I I uh tried but I stopped"])
    assert [unit["text"] for unit in units] == ["I I uh tried", "but I stopped"]

    async def drops_filler(*args, **kwargs):
        return json.dumps({"answers": [{"question": 1,
                                        "sentences": ["I I tried", "but I stopped"]}]})
    monkeypatch.setattr(scoring, "_call", drops_filler)
    with pytest.raises(scoring.ScoringError, match="changed"):
        await scoring._segment_raw(None, ["I I uh tried but I stopped"])
