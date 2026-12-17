"""Settings for speech-to-text and scoring (Gemini). All values come from .env."""

import os

from dotenv import load_dotenv

load_dotenv()

# One Gemini key works for both STT and the LLM; separate keys are also accepted.
STT_API_KEY = os.getenv("STT_API_KEY") or os.getenv("GEMINI_API_KEY", "")
LLM_API_KEY = os.getenv("LLM_API_KEY") or os.getenv("GEMINI_API_KEY", "")

STT_MODEL = os.getenv("STT_MODEL", "gemini-transcribe-1")
AUDIO_MODEL = os.getenv("AUDIO_MODEL", "gemini-3.8-flash")
LLM_MODEL = os.getenv("LLM_MODEL", "gemini-3.1-pro-preview")
# Used only if the main model fails twice; its result is marked as approximate.
LLM_FALLBACK_MODEL = os.getenv("LLM_FALLBACK_MODEL", "gemini-3.8-flash")

# AI_MOCK=1: no external calls, fixed demo answers (tests, local work without keys).
AI_MOCK = os.getenv("AI_MOCK", "").strip().lower() in ("1", "true", "yes")

API_BASE = "https://generativelanguage.googleapis.com"
STT_TIMEOUT = 90.0
LLM_TIMEOUT = 180.0

# Speech metrics. Speech recognition drops "uhm", so hesitation is found by pauses between words
# and by "stretched" words (a filler or a pause glued to the neighbour word).
FILLERS = {"um", "uh", "erm", "er", "ah", "hmm", "mm", "uhm", "eh", "umm", "uhh"}
HESITATION_SEC = 0.5
LONG_PAUSE_SEC = 1.0
STRETCHED_WORD_SEC = 2.0
ALLOWED_TAGS = {"articles", "past_tense", "fillers", "short_answers", "poor_vocabulary"}
