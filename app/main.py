import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.db import Base, engine, get_db
from app.models import Attempt, Signup
from app.questions import find_question, random_question
from app.schemas import SignupIn
from app.services import scoring, stt

BASE_DIR = Path(__file__).resolve().parent
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)  # creates tables if they don't exist yet
    yield


app = FastAPI(title="IELTS Speaking AI Trainer", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    question = random_question()
    return templates.TemplateResponse(request, "index.html", {"question": question})


@app.get("/api/question")
def get_question(part: int | None = Query(None, ge=1, le=3)):
    """Random question (optionally only from Part 1, 2 or 3)."""
    return random_question(part)


MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB, ~2 min of audio is far less

# Chrome/Android record audio/webm, Safari/iPhone record audio/mp4, Firefox may use audio/ogg.
ALLOWED_AUDIO_TYPES = {"audio/webm", "audio/mp4", "audio/ogg", "audio/mpeg", "audio/wav", "audio/x-wav"}


def question_prompt(q: dict) -> str:
    """Question text for the examiner; a Part 2 cue card goes with its bullet points."""
    if q["part"] == 2 and q["bullets"]:
        return "\n".join([q["text"], "You should say:", *[f"- {b}" for b in q["bullets"]], q["explain"]]).strip()
    return q["text"]


def save_attempt(db: Session, question_id: str, question: str, transcript: str, result: dict) -> None:
    db.add(Attempt(question_id=question_id, question=question, transcript=transcript, score_json=result))
    db.commit()


@app.post("/api/analyze")
async def analyze(
    audio: UploadFile = File(...),
    question_id: str = Form(..., max_length=20),
    db: Session = Depends(get_db),
):
    """Recorded answer -> speech-to-text -> IELTS scoring. The attempt is saved to the database."""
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
        transcript = recognized["text"]
        if not transcript.strip():
            raise HTTPException(422, "Не удалось распознать речь. Говорите ближе к микрофону и попробуйте ещё раз.")
        result = await scoring.score(
            question_prompt(question), transcript, part=question["part"], metrics=stt.speech_metrics(recognized)
        )
    except (stt.STTError, scoring.ScoringError) as e:
        logger.warning("analyze failed: %s", e)
        raise HTTPException(502, "Не удалось разобрать ответ. Попробуйте ещё раз чуть позже.") from e
    # The session is synchronous: run it in a thread so the event loop is not blocked.
    await run_in_threadpool(save_attempt, db, question_id, question["text"], transcript, result)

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
