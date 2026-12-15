# AI Speaking Assistant — IELTS Speaking trainer

Website where a user answers an IELTS Speaking question by voice and gets an AI review.

**Stack:** FastAPI + Jinja2, PostgreSQL (later), external STT + LLM APIs (later).

## Run locally

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000

## Structure

```
app/
  main.py            # routes: /, /api/question, /api/analyze (mock), /api/signup, /health
  db.py              # SQLAlchemy engine (SQLite locally, PostgreSQL via DATABASE_URL)
  models.py          # Signup table
  schemas.py         # sign-up validation (name, phone / @telegram / email)
  questions.py       # loads the question bank, random_question(part)
  data/questions.json  # Part 1–3 questions (edit here)
  templates/
    base.html        # layout: header, footer
    index.html       # question block, record button, result block
  static/
    css/style.css    # responsive styles
    js/app.js        # mic recording (MediaRecorder), upload, result rendering
```

## Status

- [x] Page skeleton: question, record button, result block (mock data)
- [x] Voice recording in browser (MediaRecorder: webm in Chrome, mp4 in Safari)
- [x] Part 1–3 questions (122 / 46 cue cards / 158), filter by Part.
      Each entry has `source`: `NEXCEL team` (written by us) or `Makkar IELTS Speaking Sep–Dec 2026` (short prompts taken from a paid book; check licensing before public launch).
- [ ] Real answer review (STT + LLM)
- [x] Sign-up form (name, contact) saved to DB

## Microphone notes

- Browsers allow the microphone only on **HTTPS** or **http://localhost** (not on a LAN IP like http://192.168.x.x).
- Chrome records `audio/webm;codecs=opus`, Safari records `audio/mp4`. The STT service must accept both.

## Database

- Locally nothing to set up: the app creates `app.db` (SQLite) and the `signups` table on start.
- On the server put PostgreSQL in `.env` (see `.env.example`):
  `DATABASE_URL=postgresql://user:password@localhost:5432/ielts`
  The table is created automatically on first start.
- See saved sign-ups locally: `python -c "import sqlite3; print(sqlite3.connect('app.db').execute('select * from signups').fetchall())"`
