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
  auth.py            # accounts: scrypt password hashes, login cookie, page/API guards
  schema_upgrade.py  # adds new columns to old tables on start (create_all can't)
  budget.py          # AI spending limit: Gemini calls and dollars per day / month (.env thresholds)
  usage.py           # token counter: input / audio / output tokens of every Gemini call and their price
  pending.py         # queue: keeps answers when the limit is reached or Gemini is down, grades later
  session_scoring.py # scores a finished session (used by /api/session/analyze and the queue)
  timeutil.py        # local time zone, start of day / month
  main.py            # routes: pages, /review, /api/question, /api/session/*, /api/analyze, /api/signup, /health
  db.py              # SQLAlchemy engine (SQLite locally, PostgreSQL via DATABASE_URL)
  models.py          # tables: users, auth_sessions, practice_sessions, attempts, signups, ai_usage, ai_tokens, queued_audio
  schemas.py         # sign-up validation (name, phone / @telegram / email)
  questions.py       # loads the question bank; ids are content hashes, stable when the list changes
  data/questions.json  # Part 1–3 questions (edit here)
  services/
    ai_config.py     # Gemini keys, model names and speech thresholds from .env
    stt.py           # Gemini transcription, word timestamps and speech metrics
    scoring.py       # part-level IELTS review, JSON validation and model fallback
    prompts/examiner_prompt.md  # examiner instructions and response schema
  templates/
    base.html        # html skeleton
    index.html       # landing for guests
    app_base.html    # app layout: header with Тренировка / История / Профиль / Выйти
    auth/            # login.html, register.html
    app/             # home (choose part), practice, result, history, profile
    info/            # how it works, scoring, FAQ (public)
    review/          # queue, AI spending and manual grading (REVIEWER_EMAILS only)
  static/
    css/style.css    # shared styles
    css/app.css      # app pages (forms, history table and chart, profile)
    js/practice.js   # mic recording (MediaRecorder), session answers, analysis -> result page
    js/report.js     # renders a saved report on the result page
    js/landing.js    # «Записаться» form on the landing
tests/               # pytest, uses a temporary SQLite file
```

## Status

- [x] Page skeleton: question, record button, result block (mock data)
- [x] Voice recording in browser (MediaRecorder: webm in Chrome, mp4 in Safari)
- [x] Part 1–3 questions (122 / 46 cue cards / 158), grouped into exam sessions.
      Each entry has `source`: `NEXCEL team` (written by us) or `Makkar IELTS Speaking Sep–Dec 2026` (short prompts taken from a paid book; check licensing before public launch).
- [x] Practice one part (4 related questions for Part 1 or 3, one cue card for Part 2) or take a full Speaking test (4 + 1 + 4 questions).
- [x] Answers are transcribed during the session, but not scored or saved to `attempts` until all questions in the selected session are complete. The selected session is scored in a single review covering all its answers.
- [x] Real answer review (Gemini STT + LLM), with a configurable demo mode
- [x] Sign-up form (name, contact) saved to DB
- [x] Accounts (email + password), separate pages, history with chart, delete my data
- [x] AI spending limit and backup plan: queue with delayed AI grading and manual review (`/review`)

## Accounts and pages

Guests see the landing page (`/`). Everything else needs an account (email + password):

| Page | What it is |
|---|---|
| `/register`, `/login` | sign up (with voice-recording consent) and log in; `POST /logout` |
| `/app` | choose Part 1 / 2 / 3 / full test, last 3 trainings |
| `/practice?mode=part&part=1`, `/practice?mode=full` | question screen with recording (`static/js/practice.js`) |
| `/results/{id}` | saved report of one training (`static/js/report.js`); only its owner can open it |
| `/history` | all trainings: scores, error tags, chart |
| `/profile` | consent on/off, «Удалить мои данные» (deletes the account and all history) |

- A guest who opens a page is sent to `/login?next=...` and comes back after logging in.
- Passwords are stored as scrypt hashes; the login cookie is HttpOnly, SameSite=Lax, 30 days.
  On the server set `COOKIE_SECURE=1` (HTTPS).
- Tables: `users`, `auth_sessions`, `practice_sessions` (mode, band, criteria, error tags, full report);
  `attempts` got `user_id` and `practice_session_id`. Old tables are upgraded on start (`schema_upgrade.py`).
- Error tags of every training are saved in `practice_sessions.tags` — ready for the «Мои слабые места» mode.
- `DAILY_SESSION_LIMIT` limits finished trainings per user per day (0 = no limit).

## Лимит трат и запасной план

Два уровня защиты от лишних трат на Gemini.

**1. Потолок в Google (настоящие деньги).** Владелец ключа (проект в Google AI Studio)
ставит месячный лимит: AI Studio → вкладка **Spend** → **Monthly spend cap**. Лимит
срабатывает с задержкой в несколько минут, поэтому ставьте его чуть ниже допустимой суммы.
Когда лимит достигнут, Gemini перестаёт отвечать до следующего месяца или до повышения
лимита, а сайт переводит новые тренировки в очередь (см. ниже), ничего не теряя.

**2. Лимит в самом сайте** (`app/budget.py`, таблица `ai_usage`). Считаются две операции:
одно распознавание ответа (`stt`) и один AI-разбор законченной части или полного теста
(`analysis`). Пороги в `.env`, 0 — без лимита:

| Переменная | Что ограничивает |
|---|---|
| `AI_DAILY_TRANSCRIPTIONS`, `AI_MONTHLY_TRANSCRIPTIONS` | распознавания ответов за день / месяц |
| `AI_DAILY_ANALYSES`, `AI_MONTHLY_ANALYSES` | AI-разборы тренировок за день / месяц |

Сутки и месяц считаются по `APP_TIMEZONE`. Полный тест = 9 распознаваний + 1 разбор,
Part 1 или Part 3 = 4 + 1, Part 2 = 1 + 1. `DAILY_SESSION_LIMIT` по-прежнему ограничивает
тренировки одного ученика в день.

**Счётчик токенов и цены** (`app/usage.py`, таблица `ai_tokens`). После каждого ответа Gemini
сохраняются модель, входные токены (текст и аудио отдельно) и выходные токены (вместе с
«размышлениями» модели, Google считает их как выход). Цена считается по `AI_PRICES` в `.env`
(долларов за 1 млн токенов, `модель=вход/выход[/аудио]`). На `/review` видно расход в токенах
и долларах за день и месяц, разбивку по моделям и среднюю цену одной оценённой тренировки.
`AI_DAILY_BUDGET_USD`, `AI_MONTHLY_BUDGET_USD` — лимит в долларах: при превышении тренировки
уходят в очередь, как при обычном лимите. Это оценка по токенам; точная сумма — в AI Studio.
В демо-режиме (`AI_MOCK=1`) Gemini не вызывается, поэтому ничего не считается: демо-тренировки
не тратят лимиты и не влияют на среднюю цену (в тестах счёт включает `AI_COUNT_MOCK_USAGE=1`).

**Запасной план: очередь** (`app/pending.py`). Если лимит исчерпан или Gemini не ответил:

- ответ сохраняется как аудиофайл в `PENDING_AUDIO_DIR` (по умолчанию `uploads/pending/`,
  папка в `.gitignore`), а законченная тренировка получает статус `queued`;
- ученик видит «Ответы сохранены, оценка будет чуть позже», в «Истории» — «В очереди»;
- каждые `QUEUE_INTERVAL_MIN` минут сайт сам пробует оценить очередь через AI, как только
  лимит позволяет и Gemini отвечает; после оценки аудио удаляется;
- через `PENDING_AUDIO_DAYS` дней неоценённая тренировка становится «Не оценено», аудио удаляется.

**Ручная проверка** (`/review`): видна только аккаунтам из `REVIEWER_EMAILS`. Там расход
за день и месяц, очередь, кнопка «Оценить очередь через AI сейчас» и ручная оценка:
прослушать ответы и поставить баллы по 4 критериям и совет ученику. Pronunciation можно
не ставить (тогда общий band не выставляется). После сохранения аудио удаляется.

Фоновая обработка очереди рассчитана на один процесс uvicorn. При нескольких воркерах
оставьте `QUEUE_INTERVAL_MIN` больше 0 только у одного или запускайте очередь отдельно.

## Gemini speech review

- Set `GEMINI_API_KEY` in `.env`, or provide separate `STT_API_KEY` and `LLM_API_KEY` values.
- `AI_MOCK=1` uses a sample review without calling Gemini; leave it empty for real speech recognition and scoring.
- Gemini receives each recording for transcription. The temporary uploaded audio file is deleted after transcription.
- Full tests receive one review covering Parts 1–3. Invalid JSON is retried, then the configured fallback model is used.
- Word timings and speech metrics support fluency feedback. A listening pass collects pronunciation evidence before audio deletion. Missing evidence leaves Pronunciation and Overall ungraded.
- The report includes a criterion scorecard with adjacent band boundaries and evidence. A corrections table shows the quoted phrase, minimal correction, plain-language explanation, speaking cue, and audio timestamp when the quote matches word timings.
- After the selected session is complete, transcripts, questions and the part review are saved to `attempts`.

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


## Сверка с преподавателями

Для пробного сравнения пяти опубликованных интервью выполните
`python -m evaluation.pilot` (из корня, с настроенным API). Скрипт использует
видео до начала комментария преподавателя. Расшифровка и наблюдения создаются
из видео, затем передаются оценщику сайта. Результаты с общим баллом канала
появляются в `evaluation-data/pilot`. Это отдельный пилот с одним опубликованным
баллом. Полная проверка сайта включает также его собственное распознавание речи.

1. Для набора записей распределите кандидатов разных уровней между calibration и
   holdout до просмотра баллов. Выбирайте разные голоса и темы в обеих группах.
   Один кандидат участвует только в одной группе.
2. Перед полным тестом участник выбирает сохранение копии для преподавателей,
   проходит все вопросы и скачивает JSON в конце. Храните экспорт в закрытой
   папке. Исходные записи находятся в файле вместе с ответами и отчётом AI.
3. Команда `python -m evaluation.compare prepare путь/к/экспорту.json S001 calibration`
   создаёт папку `evaluation-data/sessions/S001/`. Другой допустимый набор — holdout.
4. Каждый преподаватель получает только папку material (вопросы и все аудиофрагменты
   в порядке интервью) и свой файл rater1.json или rater2.json. Преподаватель
   слушает всю попытку, записывает свой идентификатор и по каждому критерию
   указывает band, evidence (номер фрагмента, время и наблюдение) и borderline
   (почему подходит именно этот балл). Результаты возвращаются координатору.
5. Координатор сверяет с аудио каждую строку verified-transcript.json, исправляет
   распознавание и ставит verified в true. Первоначальный текст остаётся в ai.json
   для разбора ошибок распознавания. При расхождении преподаватели согласуют
   оценки или привлекают третьего преподавателя и заполняют adjudication.json.
6. `python -m evaluation.compare report calibration` формирует отчёт на примерах
   для настройки. Зафиксируйте версию промпта и модели до проверки holdout.
   Соберите отчёт отдельно командой `python -m evaluation.compare report holdout`.
   Поле within_half — доля оценок с отклонением до половины балла включительно,
   bias_ai_minus_human — среднее отклонение со знаком, human_MAE — среднее
   абсолютное расхождение двух преподавателей до согласования. Проверяйте n,
   missing_ai и pending рядом с результатом. На разных версиях модели или промпта
   проводите отдельные сравнения.

7. Чтобы сравнить версию промпта с исходной на тех же входных данных, выполните
   `python -m evaluation.compare rescore calibration` и
   `python -m evaluation.compare report calibration --rescored`. HTML-таблица
   и JSON появятся рядом с исходным отчётом. Для отложенного набора используйте
   holdout после выбора версии. Повторный разбор вызывает API.
