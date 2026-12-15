from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.db import Base, engine, get_db
from app.models import Signup
from app.questions import random_question
from app.schemas import SignupIn

BASE_DIR = Path(__file__).resolve().parent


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


@app.post("/api/analyze")
async def analyze(audio: UploadFile = File(...), question: str = Form("")):
    """Receives the recorded answer. Review is still MOCK.
    Later: audio -> STT -> LLM -> real review."""
    data = await audio.read()
    if not data:
        raise HTTPException(400, "Empty audio")
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "Audio too large")

    return {
        "audio": {"filename": audio.filename, "content_type": audio.content_type, "bytes": len(data)},
        "transcript": "Well, I'm a student at the university. I study computer science and I really enjoy it...",
        "band": 6.5,
        "criteria": {
            "Fluency & Coherence": 6.5,
            "Lexical Resource": 6.0,
            "Grammatical Range & Accuracy": 6.5,
            "Pronunciation": 7.0,
        },
        "feedback": [
            "Good, natural start. Try to extend answers with a reason or example.",
            "Use more topic-specific vocabulary instead of 'really' and 'very'.",
        ],
    }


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
