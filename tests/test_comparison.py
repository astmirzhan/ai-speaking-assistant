import base64

from evaluation import compare
from app.services import scoring


def test_full_session_and_blind_comparison(user_client, monkeypatch, tmp_path):
    client = user_client  # analyze now requires a logged-in user
    questions = client.get("/api/session/questions?mode=full").json()["questions"]
    answers = [{"question_id": q["id"], "transcript": "I enjoy cooking."} for q in questions]
    response = client.post("/api/session/analyze", json={"mode": "full", "answers": answers})
    assert response.status_code == 200
    report = response.json()
    assert len(report["parts"]) == 1
    assert len(report["parts"][0]["details"]["per_answer"]) == 9
    # Exercise the file workflow with a fixture; production imports reject demo sessions.
    report["parts"][0]["model"] = "fixture"
    clip = "data:audio/webm;base64," + base64.b64encode(b"fixture").decode()
    bundle = {"report": report, "answers": [dict(a, audio=clip) for a in report["answers"]]}
    source = tmp_path / "fixture.json"
    compare.write(source, bundle)
    monkeypatch.setattr(compare, "ROOT", tmp_path / "cases")
    compare.prepare(source, "S01", "calibration")
    folder = compare.ROOT / "S01"
    assert len(list((folder / "material").glob("*.webm"))) == 9
    assert "band" not in (folder / "rater1.json").read_text().split('"criteria"')[0]
    verified = compare.read(folder / "verified-transcript.json")
    compare.write(folder / "verified-transcript.json", [dict(a, verified=True) for a in verified])
    for name, band in (("rater1", 7), ("rater2", 6), ("adjudication", 6.5)):
        path = folder / f"{name}.json"
        sheet = compare.read(path)
        sheet.update(rater=name, criteria={k: {"band": band, "evidence": "clip 1", "borderline": "reason"}
                                           for k in scoring.CRITERIA})
        compare.write(path, sheet)
    compare.summarize("calibration")
    result = compare.read(compare.ROOT / "comparison-calibration.json")
    assert result["metrics"]["Overall"] == dict(n=1, missing_ai=0, MAE=0, within_half=1,
                                               bias_ai_minus_human=0, human_MAE=1)
    compare.summarize("holdout")
    assert compare.read(compare.ROOT / "comparison-holdout.json")["cases"] == {}
