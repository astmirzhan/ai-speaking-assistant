"""IELTS Speaking scoring.

TODO(Miras): replace the mock with a call to the external LLM API (key: LLM_API_KEY in .env).
"""

import math

CRITERIA = (
    "Fluency & Coherence",
    "Lexical Resource",
    "Grammatical Range & Accuracy",
    "Pronunciation",
)


async def score(question: str, transcript: str) -> dict:
    """Grade `transcript` as an answer to `question`.

    Returns the shape the page renders (app/static/js/app.js):
    {"band": 6.5, "criteria": {<one of CRITERIA>: 0-9 in steps of 0.5}, "feedback": [str, ...]}
    """
    # TODO(Miras): ask the LLM to grade the transcript and return this shape.
    criteria = {
        "Fluency & Coherence": 6.5,
        "Lexical Resource": 6.0,
        "Grammatical Range & Accuracy": 6.5,
        "Pronunciation": 7.0,
    }
    return {
        "band": overall_band(criteria),
        "criteria": criteria,
        "feedback": [
            "Good, natural start. Try to extend answers with a reason or example.",
            "Use more topic-specific vocabulary instead of 'really' and 'very'.",
        ],
    }


def overall_band(criteria: dict[str, float]) -> float:
    """Mean of the four criteria rounded the IELTS way: .25 rounds up to .5, .75 up to the next band."""
    mean = sum(criteria[name] for name in CRITERIA) / len(CRITERIA)
    return math.floor(mean * 2 + 0.5) / 2
