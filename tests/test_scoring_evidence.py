from app.services.scoring import _ground_corrections


def test_corrections_require_words_in_the_correct_answer():
    review = {"corrections": [
        {"question": 1, "original": "…I’m happy…"},
        {"question": 1, "original": "she go home"},
        {"question": 1, "original": "he is"},
        {"question": 2, "original": "I'm happy"},
    ]}
    _ground_corrections(review, ["I'm happy. She is here.", "she go home"])
    assert review["corrections"] == [{"question": 1, "original": "…I’m happy…"}]
    assert review["unverified_corrections_count"] == 3
