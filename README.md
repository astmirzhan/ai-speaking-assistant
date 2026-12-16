# AI Speaking Assistant — IELTS Speaking trainer

Website where a user answers an IELTS Speaking question by voice and gets an AI review.

**Stack:** Python 3.12, FastAPI + Jinja2, SQLAlchemy (SQLite locally, PostgreSQL on the server), external STT + LLM APIs. The server has 1 GB RAM: no Docker, no heavy libraries.

## Run locally

```bash
python3.12 -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

pip install -r requirements-dev.txt
cp .env.example .env
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000

Tests (run before every PR):

```bash
pytest
```

## Structure

```
app/
  main.py            # routes: /, /api/question, /api/analyze, /api/signup, /health
  db.py              # SQLAlchemy engine (SQLite locally, PostgreSQL via DATABASE_URL)
  models.py          # tables: signups, attempts (question, transcript, scores)
  schemas.py         # sign-up validation (name, phone / @telegram / email)
  questions.py       # loads the question bank; ids are content hashes, stable when the list changes
  data/questions.json  # Part 1–3 questions (edit here)
  services/
    ai_config.py     # keys, models, thresholds (from .env)
    stt.py           # speech-to-text (Gemini Transcribe 1) + speech metrics
    scoring.py       # IELTS scoring (Gemini 3.8 Flash), overall band rounding
    prompts/examiner_prompt.md  # examiner prompt and JSON schema (edit without code changes)
  templates/
    base.html        # layout: header, footer
    index.html       # question block, record button, result block
  static/
    css/style.css    # responsive styles
    js/app.js        # mic recording (MediaRecorder), upload, result rendering
tests/               # pytest, uses a temporary SQLite file
```

## Status

- [x] Page skeleton: question, record button, result block (mock data)
- [x] Voice recording in browser (MediaRecorder: webm in Chrome, mp4 in Safari)
- [x] Part 1–3 questions (122 / 46 cue cards / 158), filter by Part.
      Each entry has `source`: `NEXCEL team` (written by us) or `Makkar IELTS Speaking Sep–Dec 2026` (short prompts taken from a paid book; check licensing before public launch).
- [x] Real answer review (STT + LLM): Gemini Transcribe 1 + Gemini 3.8 Flash
- [x] Sign-up form (name, contact) saved to DB

## Speech-to-text and scoring

- One Gemini API key: put it into both `STT_API_KEY` and `LLM_API_KEY` in `.env`.
- No key? Set `AI_MOCK=1`: the page works with a demo review, nothing is sent to Gemini. Tests always use it.
- The audio is uploaded to Gemini's temporary storage and deleted right after transcription; we never keep it.
- Speech recognition drops "uhm", so hesitation is measured by pauses and stretched words
  (`stt.speech_metrics`); the tags `fillers` and `short_answers` are set from these numbers.
- Scoring: one request to Gemini 3.8 Flash with `prompts/examiner_prompt.md`. Invalid JSON → one retry,
  then the fallback model (result marked `"approximate": true`). If everything fails, `/api/analyze`
  returns 502 with a message for the user.
- `/api/analyze` response: `band`, `criteria`, `feedback` (as before) plus `details` — the full review:
  `comments` (per criterion: `comment`, `borderline`), `corrections` (`original`, `corrected`, `why`,
  `type`, `recurring`), `error_tags`, `improved_answer`, `main_issue` (`issue`, `drill`, `success_check`),
  and `disclaimer` to show under the score. Explanations are in Russian, corrections in English.
- Typical time: 5–8 s recognition + 10–15 s scoring.

## Microphone notes

- Browsers allow the microphone only on **HTTPS** or **http://localhost** (not on a LAN IP like http://192.168.x.x).
- Chrome records `audio/webm;codecs=opus`, Safari records `audio/mp4`. The STT service must accept both.

## Database

- Locally nothing to set up: the app creates `app.db` (SQLite) and the tables on start.
- On the server put PostgreSQL in `.env` (see `.env.example`):
  `DATABASE_URL=postgresql://user:password@localhost:5432/ielts`
  The table is created automatically on first start.
- See saved sign-ups locally: `python -c "import sqlite3; print(sqlite3.connect('app.db').execute('select * from signups').fetchall())"`

## Team

| Area | Files | Owner |
|---|---|---|
| Speech-to-text and scoring | `app/services/` | Miras |
| Pages, styles, recording UI, question bank | `app/templates/`, `app/static/`, `app/data/questions.json` | Bektas |
| App setup, database, API, deploy | `app/main.py`, `app/db.py`, `app/models.py`, server | Mirzhan |
| Site texts and the offer | texts in `app/templates/` | Rahima |

Workflow:

- One branch per Trello card, e.g. `feat/stt-api`, `fix/record-safari`.
- Open a pull request into `main`; Mirzhan reviews and merges. Nobody pushes to `main` directly.
- Run `pytest` before opening a PR.
- Never commit `.env` or API keys. A new setting goes into `.env.example` with an empty value.
- `requirements.txt` has exact versions; when you add a library, pin it the same way.
