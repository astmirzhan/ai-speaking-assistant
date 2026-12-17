from contextlib import asynccontextmanager
import logging
from pathlib import Path
import re

from datetime import datetime, time, timezone
import os

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import auth, schema_upgrade
from app.auth import LoginRequired, current_user, page_user, require_user
from app.db import Base, engine, get_db
from app.models import Attempt, AuthSession, PracticeSession, Signup, User
from app.questions import find_question, random_question, session_questions
from app.schemas import SessionAnalysisIn, SignupIn
from app.services import scoring, stt

BASE_DIR = Path(__file__).resolve().parent
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)  # creates tables if they don't exist yet
    added = schema_upgrade.upgrade(engine)  # new columns in old tables (see schema_upgrade.py)
    if added:
        logger.info("schema upgraded: %s", ", ".join(added))
    yield


app = FastAPI(title="IELTS Speaking AI Trainer", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")

# Dates are stored in UTC and shown in the students' time zone (Kazakhstan by default).
try:
    from zoneinfo import ZoneInfo
    LOCAL_TZ = ZoneInfo(os.getenv("APP_TIMEZONE", "Asia/Almaty"))
except Exception:  # no time zone data on the machine
    from datetime import timedelta
    LOCAL_TZ = timezone(timedelta(hours=5))


def to_local(dt: datetime) -> datetime:
    if dt.tzinfo is None:  # SQLite returns naive UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(LOCAL_TZ)


templates.env.filters["local"] = lambda dt, fmt="%d.%m.%Y %H:%M": to_local(dt).strftime(fmt) if dt else ""


@app.exception_handler(LoginRequired)
async def login_required(request: Request, exc: LoginRequired):
    from urllib.parse import quote
    return RedirectResponse(f"/login?next={quote(exc.next_url)}", status_code=303)


def render(request: Request, template: str, user: User | None = None, **context):
    return templates.TemplateResponse(request, template, {"user": user, **context})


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
                  chart=history_chart(list(reversed(rows[:20]))))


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
    today = datetime.now(LOCAL_TZ).date()  # «today» in the students' time zone
    start = datetime.combine(today, time.min, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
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


def question_prompt(question: dict) -> str:
    if question["part"] == 2 and question.get("bullets"):
        return "\n".join([question["text"], "You should say:",
                          *[f"- {bullet}" for bullet in question["bullets"]],
                          question.get("explain", "")]).strip()
    return question["text"]


def correction_timestamp(quote: str, word_timings: list) -> str | None:
    """Find the quoted transcript words in STT timings and format their audio position."""
    def tokens(value: str) -> list[str]:
        return re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", (value or "").lower())

    target = tokens(quote)
    timed_words = [item.model_dump() if hasattr(item, "model_dump") else item for item in word_timings]
    spoken = [tokens(item.get("word", "")) for item in timed_words]
    spoken = [parts[0] if parts else "" for parts in spoken]
    if not target or len(target) > len(spoken):
        return None
    for start in range(len(spoken) - len(target) + 1):
        if spoken[start:start + len(target)] != target:
            continue
        first = timed_words[start].get("start")
        last = timed_words[start + len(target) - 1].get("end")
        if first is None or last is None:
            return None
        def fmt(seconds: float) -> str:
            seconds = max(0, int(float(seconds)))
            return f"{seconds // 60:02d}:{seconds % 60:02d}"
        left, right = fmt(first), fmt(last)
        return left if left == right else f"{left}–{right}"
    return None


@app.post("/api/session/transcribe")
async def transcribe_session_answer(
    audio: UploadFile = File(...),
    question_id: str = Form(..., max_length=20),
    consent: bool = Form(...),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Transcribe one answer without scoring or saving it before the session is complete."""
    if not consent or user.consent_at is None:
        raise HTTPException(400, "Recording consent is required")
    if sessions_left_today(db, user) == 0:
        raise HTTPException(429, "На сегодня лимит тренировок исчерпан. Возвращайтесь завтра.")
    question = find_question(question_id)
    if question is None:
        raise HTTPException(404, "Unknown question")
    data, content_type = await read_audio(audio)
    try:
        recognized = await stt.transcribe_detailed(data, content_type)
    except stt.STTError as e:
        logger.warning("session transcription failed: %s", e)
        raise HTTPException(502, "Не удалось распознать ответ. Попробуйте ещё раз чуть позже.") from e
    transcript = recognized["text"].strip()
    if not transcript:
        raise HTTPException(422, "Не удалось распознать речь. Говорите ближе к микрофону и попробуйте ещё раз.")
    return {"question_id": question_id, "transcript": transcript,
            "metrics": stt.speech_metrics(recognized), "word_timings": recognized["words"]}


@app.post("/api/session/analyze")
async def analyze_session(payload: SessionAnalysisIn, user: User = Depends(require_user),
                          db: Session = Depends(get_db)):
    """Score and persist answers only after a complete one-part or full-test session."""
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
    if any(not answer.transcript.strip() for answer in answers):
        raise HTTPException(422, "Every answer must contain a transcript")

    actual_parts = [question["part"] for question in questions]
    expected_parts = [1, 1, 1, 1, 2, 3, 3, 3, 3] if payload.mode == "full" else [payload.part] * expected_count
    if actual_parts != expected_parts:
        raise HTTPException(422, "Answers do not match the selected session")

    from app.services.scoring import CRITERIA, overall_band
    part_reviews = []
    try:
        for part_number in sorted(set(actual_parts)):
            indexes = [i for i, question in enumerate(questions) if question["part"] == part_number]
            result = await scoring.score_part(
                [question_prompt(questions[i]) for i in indexes],
                [answers[i].transcript.strip() for i in indexes],
                part=part_number,
                metrics=[answers[i].metrics for i in indexes],
            )
            for correction in result["details"].get("corrections", []):
                local_index = correction.get("question", 0) - 1
                if 0 <= local_index < len(indexes):
                    correction["timestamp"] = correction_timestamp(
                        correction.get("original", ""), answers[indexes[local_index]].word_timings
                    )
            part_reviews.append({"part": part_number, **result})
    except scoring.ScoringError as e:
        logger.warning("session scoring failed: %s", e)
        raise HTTPException(502, "Не удалось разобрать ответы. Попробуйте ещё раз чуть позже.") from e

    reviews_by_part = {item["part"]: item for item in part_reviews}
    scored_answers = []
    rows = []
    for answer, question in zip(answers, questions):
        part_review = reviews_by_part[question["part"]]
        scored_answers.append({
            "question_id": answer.question_id,
            "part": question["part"],
            "question": question["text"],
            "transcript": answer.transcript.strip(),
            "metrics": answer.metrics,
            "part_review": part_review,
        })
        rows.append(Attempt(question_id=answer.question_id, question=question["text"],
                            transcript=answer.transcript.strip(), score_json=part_review, user_id=user.id))

    criteria = {
        name: round(sum(item["criteria"][name] for item in part_reviews) / len(part_reviews) * 2) / 2
        for name in CRITERIA
    }
    feedback = list(dict.fromkeys(
        f"Part {item['part']}: {tip}" for item in part_reviews for tip in item["feedback"]
    ))[:8]
    mean_score = sum(criteria.values()) / len(CRITERIA)
    report = {
        "mode": payload.mode,
        "part": payload.part,
        "answer_count": len(scored_answers),
        "band": overall_band(criteria),
        "mean_score": mean_score,
        "criteria": criteria,
        "feedback": feedback,
        "answers": scored_answers,
        "parts": part_reviews,
        "disclaimer": scoring.DISCLAIMER,
    }
    tags = sorted({t.get("tag") for item in part_reviews for t in item["details"].get("error_tags", [])
                   if isinstance(t, dict) and t.get("tag")})
    session_row = PracticeSession(user_id=user.id, mode=payload.mode, part=payload.part,
                                  band=report["band"], criteria=criteria, tags=tags, result=report)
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

    try:
        recognized = await stt.transcribe_detailed(data, content_type)
    except stt.STTError as e:
        logger.warning("answer transcription failed: %s", e)
        raise HTTPException(502, "Не удалось распознать ответ. Проверьте настройки Gemini и попробуйте позже.") from e
    transcript = recognized["text"].strip()
    if not transcript:
        raise HTTPException(422, "Не удалось распознать речь. Говорите ближе к микрофону и попробуйте ещё раз.")
    try:
        result = await scoring.score(question_prompt(question), transcript,
                                     part=question["part"], metrics=stt.speech_metrics(recognized))
    except (stt.STTError, scoring.ScoringError) as e:
        logger.warning("answer analysis failed: %s", e)
        raise HTTPException(502, "Не удалось разобрать ответ. Проверьте настройки Gemini и попробуйте позже.") from e
    # The session is synchronous: run it in a thread so the event loop is not blocked.
    await run_in_threadpool(save_attempt, db, question_id, question["text"], transcript, result, user.id)

    return {"question_id": question_id, "transcript": transcript, **result}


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
