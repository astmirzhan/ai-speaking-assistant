import asyncio
from contextlib import asynccontextmanager
import logging
from pathlib import Path

from datetime import datetime, timezone
import os

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import auth, budget, pending, schema_upgrade, usage
from app.auth import LoginRequired, current_user, page_user, require_user
from app.db import Base, engine, get_db
from app.models import AITokens, AIUsage, Attempt, AuthSession, PracticeSession, QueuedAudio, Signup, User
from app.questions import find_question, random_question, session_questions
from app.schemas import SessionAnalysisIn, SignupIn
from app.services import scoring, stt
from app.session_scoring import correction_timestamp, question_prompt, score_session  # noqa: F401
from app.timeutil import LOCAL_TZ, day_start_utc, to_local  # noqa: F401

BASE_DIR = Path(__file__).resolve().parent
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)  # creates tables if they don't exist yet
    added = schema_upgrade.upgrade(engine)  # new columns in old tables (see schema_upgrade.py)
    if added:
        logger.info("schema upgraded: %s", ", ".join(added))
    queue_task = asyncio.create_task(pending.run_forever())  # delayed grading (app/pending.py)
    yield
    queue_task.cancel()


app = FastAPI(title="IELTS Speaking AI Trainer", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")

# Dates are stored in UTC and shown in the students' time zone (Kazakhstan by default, app/timeutil.py).
templates.env.filters["local"] = lambda dt, fmt="%d.%m.%Y %H:%M": to_local(dt).strftime(fmt) if dt else ""


@app.exception_handler(LoginRequired)
async def login_required(request: Request, exc: LoginRequired):
    from urllib.parse import quote
    return RedirectResponse(f"/login?next={quote(exc.next_url)}", status_code=303)


def render(request: Request, template: str, user: User | None = None, **context):
    return templates.TemplateResponse(request, template,
                                      {"user": user, "reviewer": is_reviewer(user),
                                       "retention_days": pending.retention_days(), **context})


def is_reviewer(user: User | None) -> bool:
    """People who may grade queued sessions by hand: emails listed in REVIEWER_EMAILS (.env)."""
    if user is None:
        return False
    allowed = {auth.normalize_email(e) for e in os.getenv("REVIEWER_EMAILS", "").split(",") if e.strip()}
    return user.email in allowed


MODE_LABELS = {("part", 1): "Part 1", ("part", 2): "Part 2", ("part", 3): "Part 3", ("full", None): "Полный тест"}


def mode_label(mode: str, part: int | None) -> str:
    return MODE_LABELS.get((mode, part), mode)


@app.get("/", response_class=HTMLResponse)
def index(request: Request, user: User | None = Depends(current_user)):
    """Public landing page for guests; logged-in students go straight to the app."""
    if user is not None:
        return RedirectResponse("/app", status_code=303)
    return render(request, "index.html")


@app.get("/how-it-works", response_class=HTMLResponse)
def how_page(request: Request, user: User | None = Depends(current_user)):
    return render(request, "info/how.html", user, active="how")


@app.get("/scoring", response_class=HTMLResponse)
def scoring_page(request: Request, user: User | None = Depends(current_user)):
    return render(request, "info/scoring.html", user, active="scoring")


@app.get("/faq", response_class=HTMLResponse)
def faq_page(request: Request, user: User | None = Depends(current_user)):
    return render(request, "info/faq.html", user, active="faq")


# ---------- accounts ----------

@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request, next: str | None = None, user: User | None = Depends(current_user)):
    if user is not None:
        return RedirectResponse(auth.safe_next(next), status_code=303)
    return render(request, "auth/register.html", next=auth.safe_next(next))


@app.post("/register")
def register(request: Request, email: str = Form(""), password: str = Form(""), password2: str = Form(""),
             consent: bool = Form(False), next: str = Form("/app"), db: Session = Depends(get_db)):
    email = auth.normalize_email(email)
    error = auth.check_credentials(email, password)
    if error is None and password != password2:
        error = "Пароли не совпадают"
    if error is None and db.scalar(select(User).where(User.email == email)):
        error = "Этот email уже зарегистрирован. Войдите или используйте другой."
    if error:
        return render(request, "auth/register.html", error=error, email=email, next=auth.safe_next(next),
                      consent=consent)
    user = User(email=email, password_hash=auth.hash_password(password),
                consent_at=datetime.now(timezone.utc) if consent else None)
    db.add(user)
    db.commit()
    response = RedirectResponse(auth.safe_next(next), status_code=303)
    auth.start_session(db, response, user)
    return response


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str | None = None, user: User | None = Depends(current_user)):
    if user is not None:
        return RedirectResponse(auth.safe_next(next), status_code=303)
    return render(request, "auth/login.html", next=auth.safe_next(next))


@app.post("/login")
def login(request: Request, email: str = Form(""), password: str = Form(""), next: str = Form("/app"),
          db: Session = Depends(get_db)):
    email = auth.normalize_email(email)
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not auth.verify_password(password, user.password_hash):
        return render(request, "auth/login.html", error="Неверный email или пароль", email=email,
                      next=auth.safe_next(next))
    response = RedirectResponse(auth.safe_next(next), status_code=303)
    auth.start_session(db, response, user)
    return response


@app.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    response = RedirectResponse("/", status_code=303)
    auth.end_session(db, request, response)
    return response


# ---------- app pages ----------

@app.get("/app", response_class=HTMLResponse)
def app_home(request: Request, user: User = Depends(page_user), db: Session = Depends(get_db)):
    """Choose what to practise; the latest sessions are shown below."""
    recent = db.scalars(select(PracticeSession).where(PracticeSession.user_id == user.id)
                        .order_by(PracticeSession.created_at.desc()).limit(3)).all()
    return render(request, "app/home.html", user, recent=recent, mode_label=mode_label,
                  limit_left=sessions_left_today(db, user))


@app.get("/practice", response_class=HTMLResponse)
def practice_page(request: Request, mode: str = Query("part", pattern="^(part|full)$"),
                  part: int | None = Query(None, ge=1, le=3), user: User = Depends(page_user),
                  db: Session = Depends(get_db)):
    if mode == "part" and part is None:
        return RedirectResponse("/app", status_code=303)
    if mode == "full":
        part = None
    return render(request, "app/practice.html", user, mode=mode, part=part, title=mode_label(mode, part),
                  limit_left=sessions_left_today(db, user))


@app.get("/results/{session_id}", response_class=HTMLResponse)
def result_page(request: Request, session_id: int, user: User = Depends(page_user), db: Session = Depends(get_db)):
    row = db.get(PracticeSession, session_id)
    if row is None or row.user_id != user.id:  # someone else's result looks the same as a missing one
        raise HTTPException(404, "Результат не найден")
    return render(request, "app/result.html", user, session=row, report=row.result,
                  title=mode_label(row.mode, row.part))


@app.get("/history", response_class=HTMLResponse)
def history_page(request: Request, user: User = Depends(page_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(PracticeSession).where(PracticeSession.user_id == user.id)
                      .order_by(PracticeSession.created_at.desc())).all()
    return render(request, "app/history.html", user, sessions=rows, mode_label=mode_label,
                  chart=history_chart([r for r in reversed(rows[:20]) if r.status == "done"]))


@app.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request, user: User = Depends(page_user), db: Session = Depends(get_db)):
    total = db.scalar(select(func.count()).select_from(PracticeSession)
                      .where(PracticeSession.user_id == user.id))
    return render(request, "app/profile.html", user, total=total, message=request.query_params.get("m"))


@app.post("/profile/consent")
def profile_consent(consent: bool = Form(False), user: User = Depends(page_user), db: Session = Depends(get_db)):
    user.consent_at = datetime.now(timezone.utc) if consent else None
    db.commit()
    return RedirectResponse("/profile?m=consent", status_code=303)


@app.post("/profile/delete")
def profile_delete(request: Request, confirm_email: str = Form(""), user: User = Depends(page_user),
                   db: Session = Depends(get_db)):
    """«Удалить мои данные»: the account, every session, answer and login is removed."""
    if auth.normalize_email(confirm_email) != user.email:
        return RedirectResponse("/profile?m=confirm", status_code=303)
    delete_user_data(db, user)
    response = RedirectResponse("/?deleted=1", status_code=303)
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return response


def delete_user_data(db: Session, user: User) -> None:
    # Explicit deletes: SQLite does not enforce ON DELETE CASCADE by default.
    refs = db.scalars(select(QueuedAudio.id).where(QueuedAudio.user_id == user.id)).all()
    pending.delete_audio(db, list(refs))  # kept recordings are files on disk, not only rows
    # AI usage stays for the month's spending count, but no longer points to the person.
    db.query(AIUsage).filter(AIUsage.user_id == user.id).update({AIUsage.user_id: None})
    db.query(AITokens).filter(AITokens.user_id == user.id).update({AITokens.user_id: None})
    db.execute(delete(Attempt).where(Attempt.user_id == user.id))
    db.execute(delete(PracticeSession).where(PracticeSession.user_id == user.id))
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    db.delete(user)
    db.commit()


@app.post("/api/me/consent")
def api_consent(user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Consent given on the practice page (the first time a student records)."""
    if user.consent_at is None:
        user.consent_at = datetime.now(timezone.utc)
        db.commit()
    return {"ok": True}


# Finished sessions per user per day; 0 = no limit. The value is set by the project lead (Tarlan).
DAILY_SESSION_LIMIT = int(os.getenv("DAILY_SESSION_LIMIT", "0") or 0)


def sessions_left_today(db: Session, user: User) -> int | None:
    if DAILY_SESSION_LIMIT <= 0:
        return None
    start = day_start_utc()  # «today» in the students' time zone
    done = db.scalar(select(func.count()).select_from(PracticeSession)
                     .where(PracticeSession.user_id == user.id, PracticeSession.created_at >= start))
    return max(DAILY_SESSION_LIMIT - (done or 0), 0)


CHART_SERIES = [  # (key in criteria or "band", label, colour)
    ("band", "Overall", "#0e5a43"),
    ("Fluency & Coherence", "Fluency", "#ffad66"),
    ("Lexical Resource", "Lexical", "#5b8def"),
    ("Grammatical Range & Accuracy", "Grammar", "#c2410c"),
    ("Pronunciation", "Pronunciation", "#8b5cf6"),
]


def history_chart(rows: list[PracticeSession]) -> dict | None:
    """Points for a small SVG line chart of scores over sessions (oldest first)."""
    if len(rows) < 2:
        return None
    width, height, pad = 640, 220, 32
    lo, hi = 3.0, 9.0
    step = (width - 2 * pad) / (len(rows) - 1)

    def y(v: float) -> float:
        v = min(max(v, lo), hi)
        return round(height - pad - (v - lo) / (hi - lo) * (height - 2 * pad), 1)

    series = []
    for key, label, colour in CHART_SERIES:
        pts = []
        for i, r in enumerate(rows):
            v = r.band if key == "band" else (r.criteria or {}).get(key)
            if v is not None:
                pts.append(f"{round(pad + i * step, 1)},{y(float(v))}")
        series.append({"label": label, "colour": colour, "points": " ".join(pts), "main": key == "band"})
    grid = [{"v": v, "y": y(v)} for v in (4, 5, 6, 7, 8, 9)]
    labels = [{"x": round(pad + i * step, 1), "text": to_local(r.created_at).strftime("%d.%m")}
              for i, r in enumerate(rows)]
    return {"width": width, "height": height, "pad": pad, "series": series, "grid": grid, "labels": labels}


@app.get("/api/question")
def get_question(part: int | None = Query(None, ge=1, le=3)):
    """Random question (optionally only from Part 1, 2 or 3)."""
    return random_question(part)


@app.get("/api/session/questions")
def get_session_questions(mode: str = Query(..., pattern="^(part|full)$"), part: int | None = Query(None, ge=1, le=3)):
    """Return the question sequence for one selected part or a full Speaking test."""
    if mode == "full" and part is not None:
        raise HTTPException(422, "A full test does not accept a part parameter")
    if mode == "part" and part is None:
        raise HTTPException(422, "Select Part 1, 2 or 3")
    return {"mode": mode, "part": part, "questions": session_questions(part if mode == "part" else None)}


MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB, ~2 min of audio is far less

# Chrome/Android record audio/webm, Safari/iPhone record audio/mp4, Firefox may use audio/ogg.
ALLOWED_AUDIO_TYPES = {"audio/webm", "audio/mp4", "audio/ogg", "audio/mpeg", "audio/wav", "audio/x-wav"}


def save_attempt(db: Session, question_id: str, question: str, transcript: str, result: dict,
                 user_id: int | None = None) -> None:
    db.add(Attempt(question_id=question_id, question=question, transcript=transcript, score_json=result,
                   user_id=user_id))
    db.commit()


async def read_audio(audio: UploadFile) -> tuple[bytes, str]:
    content_type = (audio.content_type or "").split(";")[0].strip().lower()
    if content_type not in ALLOWED_AUDIO_TYPES:
        raise HTTPException(415, "Unsupported audio format")
    data = await audio.read(MAX_AUDIO_BYTES + 1)
    if not data:
        raise HTTPException(400, "Empty audio")
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "Audio too large")
    return data, content_type


@app.post("/api/session/transcribe")
async def transcribe_session_answer(
    audio: UploadFile = File(...),
    question_id: str = Form(..., max_length=20),
    consent: bool = Form(...),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Transcribe one answer without scoring or saving it before the session is complete.

    If the AI limit is reached or Gemini does not answer, the recording is kept on the server
    (pending=True) and the session will be graded later from the queue (app/pending.py).
    """
    if not consent or user.consent_at is None:
        raise HTTPException(400, "Recording consent is required")
    if sessions_left_today(db, user) == 0:
        raise HTTPException(429, "На сегодня лимит тренировок исчерпан. Возвращайтесь завтра.")
    question = find_question(question_id)
    if question is None:
        raise HTTPException(404, "Unknown question")
    data, content_type = await read_audio(audio)

    def keep_for_later(reason: str) -> dict:
        ref = pending.store_audio(db, user.id, question_id, data, content_type)
        return {"question_id": question_id, "transcript": "", "metrics": {}, "word_timings": [],
                "pending": True, "audio_ref": ref, "reason": reason}

    if not budget.available(db, "stt"):
        return keep_for_later("limit")
    budget.record(db, "stt", user.id)
    try:
        with budget.tracked(db, "stt", user.id):
            recognized = await stt.transcribe_detailed(data, content_type)
    except stt.STTError as e:
        logger.warning("session transcription failed, answer kept for the queue: %s", e)
        return keep_for_later("unavailable")
    transcript = recognized["text"].strip()
    if not transcript:
        raise HTTPException(422, "Не удалось распознать речь. Говорите ближе к микрофону и попробуйте ещё раз.")
    return {"question_id": question_id, "transcript": transcript,
            "metrics": stt.speech_metrics(recognized), "word_timings": recognized["words"]}


@app.post("/api/session/analyze")
async def analyze_session(payload: SessionAnalysisIn, user: User = Depends(require_user),
                          db: Session = Depends(get_db)):
    """Score and persist answers only after a complete one-part or full-test session.

    When some answers are still audio only, the AI limit is reached or the AI fails,
    the session is saved as «queued» instead of returning an error.
    """
    answers = payload.answers
    if payload.mode == "full" and payload.part is not None:
        raise HTTPException(422, "A full test does not accept a part parameter")
    if payload.mode == "part" and payload.part not in (1, 2, 3):
        raise HTTPException(422, "Select Part 1, 2 or 3")
    expected_count = 9 if payload.mode == "full" else (1 if payload.part == 2 else 4)
    if len(answers) != expected_count:
        raise HTTPException(422, f"This session needs {expected_count} completed answers")
    if len({answer.question_id for answer in answers}) != len(answers):
        raise HTTPException(422, "Each session question must be answered once")
    questions = [find_question(answer.question_id) for answer in answers]
    if any(question is None for question in questions):
        raise HTTPException(404, "Unknown question in session")
    for answer in answers:
        if answer.transcript.strip():
            continue
        kept = db.get(QueuedAudio, answer.audio_ref) if answer.audio_ref else None
        if kept is None or kept.user_id != user.id or kept.question_id != answer.question_id:
            raise HTTPException(422, "Every answer must contain a transcript")

    actual_parts = [question["part"] for question in questions]
    expected_parts = [1, 1, 1, 1, 2, 3, 3, 3, 3] if payload.mode == "full" else [payload.part] * expected_count
    if actual_parts != expected_parts:
        raise HTTPException(422, "Answers do not match the selected session")

    data = [{"question_id": a.question_id, "transcript": a.transcript.strip(), "metrics": a.metrics,
             "word_timings": [w.model_dump() for w in a.word_timings], "audio_ref": a.audio_ref}
            for a in answers]

    def queued(reason: str) -> dict:
        session_id = pending.queue_session(db, user.id, payload.mode, payload.part, data, reason)
        return {"queued": True, "reason": reason, "session_id": session_id, "result_url": f"/results/{session_id}"}

    if any(not a["transcript"] for a in data):  # some answers are audio only
        return queued("unavailable" if budget.available(db, "stt") else "limit")
    if not budget.available(db, "analysis"):
        return queued("limit")
    budget.record(db, "analysis", user.id)
    try:
        with budget.tracked(db, "analysis", user.id):
            report, tags = await score_session(payload.mode, payload.part, data)
    except scoring.ScoringError as e:
        logger.warning("session scoring failed, session queued: %s", e)
        return queued("unavailable")

    rows = [Attempt(question_id=a["question_id"], question=item["question"], transcript=a["transcript"],
                    score_json=report["parts"][0], user_id=user.id) for a, item in zip(data, report["answers"])]
    session_row = PracticeSession(user_id=user.id, mode=payload.mode, part=payload.part,
                                  band=report["band"], criteria=report["criteria"], tags=tags, result=report)
    session_id = await run_in_threadpool(save_session, db, session_row, rows)
    return {**report, "session_id": session_id, "result_url": f"/results/{session_id}"}


def save_session(db: Session, session_row: PracticeSession, rows: list[Attempt]) -> int:
    db.add(session_row)
    db.flush()  # gives session_row.id
    for row in rows:
        row.practice_session_id = session_row.id
    db.add_all(rows)
    db.commit()
    return session_row.id


@app.post("/api/analyze")
async def analyze(
    audio: UploadFile = File(...),
    question_id: str = Form(..., max_length=20),
    consent: bool = Form(...),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Recorded answer -> speech-to-text -> IELTS scoring. The attempt is saved to the database."""
    if not consent or user.consent_at is None:
        raise HTTPException(400, "Recording consent is required")

    question = find_question(question_id)
    if question is None:
        raise HTTPException(404, "Unknown question")

    content_type = (audio.content_type or "").split(";")[0].strip().lower()
    if content_type not in ALLOWED_AUDIO_TYPES:
        raise HTTPException(415, "Unsupported audio format")

    data = await audio.read(MAX_AUDIO_BYTES + 1)
    if not data:
        raise HTTPException(400, "Empty audio")
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "Audio too large")

    if not (budget.available(db, "stt") and budget.available(db, "analysis")):
        raise HTTPException(503, "Лимит AI-оценок на сегодня исчерпан. Попробуйте позже.")
    budget.record(db, "stt", user.id)
    try:
        with budget.tracked(db, "stt", user.id):
            recognized = await stt.transcribe_detailed(data, content_type)
    except stt.STTError as e:
        logger.warning("answer transcription failed: %s", e)
        raise HTTPException(502, "Не удалось распознать ответ. Проверьте настройки Gemini и попробуйте позже.") from e
    transcript = recognized["text"].strip()
    if not transcript:
        raise HTTPException(422, "Не удалось распознать речь. Говорите ближе к микрофону и попробуйте ещё раз.")
    budget.record(db, "analysis", user.id)
    try:
        with budget.tracked(db, "analysis", user.id):
            result = await scoring.score(question_prompt(question), transcript,
                                         part=question["part"], metrics=stt.speech_metrics(recognized))
    except (stt.STTError, scoring.ScoringError) as e:
        logger.warning("answer analysis failed: %s", e)
        raise HTTPException(502, "Не удалось разобрать ответ. Проверьте настройки Gemini и попробуйте позже.") from e
    # The session is synchronous: run it in a thread so the event loop is not blocked.
    await run_in_threadpool(save_attempt, db, question_id, question["text"], transcript, result, user.id)

    return {"question_id": question_id, "transcript": transcript, **result}


# ---------- review: the queue, AI spending and manual grading (REVIEWER_EMAILS) ----------

BAND_CHOICES = [x / 2 for x in range(0, 19)]  # 0.0 … 9.0 in steps of 0.5


def reviewer_user(user: User = Depends(page_user)) -> User:
    if not is_reviewer(user):
        raise HTTPException(404, "Not found")  # the page does not exist for students
    return user


@app.get("/review", response_class=HTMLResponse)
def review_list(request: Request, user: User = Depends(reviewer_user), db: Session = Depends(get_db)):
    queued = db.scalars(select(PracticeSession).where(PracticeSession.status == "queued")
                        .order_by(PracticeSession.created_at)).all()
    return render(request, "review/list.html", user, active="review", queued=queued, usage=budget.summary(db),
                  tokens=budget.token_summary(db), prices_set=bool(usage.prices()),
                  mode_label=mode_label, retention=pending.retention_days(), message=request.query_params.get("m"))


@app.post("/review/process")
async def review_process(user: User = Depends(reviewer_user)):
    """«Оценить очередь сейчас»: the same run the background loop does."""
    stats = await pending.process_queue()
    if stats.get("skipped"):
        return RedirectResponse("/review?m=busy", status_code=303)
    return RedirectResponse(f"/review?m=run&g={stats['graded']}&w={stats['waiting']}", status_code=303)


@app.get("/review/{session_id:int}", response_class=HTMLResponse)
def review_session(request: Request, session_id: int, user: User = Depends(reviewer_user),
                   db: Session = Depends(get_db)):
    row = db.get(PracticeSession, session_id)
    if row is None or row.status != "queued":
        return RedirectResponse("/review?m=gone", status_code=303)
    return render(request, "review/session.html", user, active="review", session=row, mode_label=mode_label,
                  criteria=scoring.CRITERIA, choices=BAND_CHOICES, error=request.query_params.get("e"))


@app.post("/review/{session_id:int}")
async def review_grade(request: Request, session_id: int, user: User = Depends(reviewer_user),
                       db: Session = Depends(get_db)):
    """Manual grade: four criteria (pronunciation may be left out) and a comment for the student."""
    row = db.get(PracticeSession, session_id)
    if row is None or row.status != "queued":
        return RedirectResponse("/review?m=gone", status_code=303)
    form = await request.form()
    criteria = {}
    for index, name in enumerate(scoring.CRITERIA):
        value = str(form.get(f"c{index}", "")).strip()
        if value == "" and name == "Pronunciation":
            criteria[name] = None  # e.g. no recording left to listen to
            continue
        try:
            criteria[name] = float(value)
        except ValueError:
            return RedirectResponse(f"/review/{session_id}?e=criteria", status_code=303)
        if criteria[name] not in BAND_CHOICES:
            return RedirectResponse(f"/review/{session_id}?e=criteria", status_code=303)
    comment = str(form.get("comment", "")).strip()[:2000]
    band = scoring.overall_band(criteria)
    scored = [v for v in criteria.values() if v is not None]
    report = {
        "mode": row.mode, "part": row.part, "answer_count": len(row.result.get("answers", [])),
        "band": band, "mean_score": sum(scored) / len(scored) if band is not None else None,
        "criteria": criteria, "feedback": [comment] if comment else [],
        "answers": [{"question_id": a["question_id"], "part": a["part"], "question": a["question"],
                     "transcript": a.get("transcript") or "(ответ прослушан проверяющим)",
                     "metrics": a.get("metrics") or {}} for a in row.result.get("answers", [])],
        "parts": [], "graded_by": "manual",
        "disclaimer": "Оценку поставил проверяющий вручную. Это ориентир, а не официальный результат IELTS.",
    }
    pending.finish_session(db, row, report, tags=[])
    return RedirectResponse("/review?m=graded", status_code=303)


@app.get("/review/audio/{ref}")
def review_audio(ref: str, user: User = Depends(reviewer_user), db: Session = Depends(get_db)):
    kept = db.get(QueuedAudio, ref)
    if kept is None or not Path(kept.path).exists():
        raise HTTPException(404, "Запись уже удалена")
    return FileResponse(kept.path, media_type=kept.mime)


@app.post("/api/signup", status_code=201)
def signup(data: SignupIn, db: Session = Depends(get_db)):
    """«Записаться» form: saves name + contact."""
    row = Signup(name=data.name, contact=data.contact)
    db.add(row)
    db.commit()
    return {"ok": True, "id": row.id}


@app.get("/health")
def health():
    return {"status": "ok"}
