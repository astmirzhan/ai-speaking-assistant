import logging
from contextlib import asynccontextmanager
import logging
from pathlib import Path
import re

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.db import Base, engine, get_db
from app.models import Attempt, Signup
from app.questions import find_question, random_question, session_questions
from app.schemas import SessionAnalysisIn, SignupIn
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


def question_prompt(q: dict) -> str:
    """Question text for the examiner; a Part 2 cue card goes with its bullet points."""
    if q["part"] == 2 and q["bullets"]:
        return "\n".join([q["text"], "You should say:", *[f"- {b}" for b in q["bullets"]], q["explain"]]).strip()
    return q["text"]


def save_attempt(db: Session, question_id: str, question: str, transcript: str, result: dict) -> None:
    db.add(Attempt(question_id=question_id, question=question, transcript=transcript, score_json=result))
    db.commit()


def save_attempts(db: Session, rows: list[Attempt]) -> None:
    db.add_all(rows)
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
):
    """Transcribe one answer without scoring or saving it before the session is complete."""
    if not consent:
        raise HTTPException(400, "Recording consent is required")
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
async def analyze_session(payload: SessionAnalysisIn, db: Session = Depends(get_db)):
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
                            transcript=answer.transcript.strip(), score_json=part_review))

    criteria = {
        name: round(sum(item["criteria"][name] for item in part_reviews) / len(part_reviews) * 2) / 2
        for name in CRITERIA
    }
    feedback = list(dict.fromkeys(
        f"Part {item['part']}: {tip}" for item in part_reviews for tip in item["feedback"]
    ))[:8]
    mean_score = sum(criteria.values()) / len(CRITERIA)
    await run_in_threadpool(save_attempts, db, rows)
    return {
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


@app.post("/api/analyze")
async def analyze(
    audio: UploadFile = File(...),
    question_id: str = Form(..., max_length=20),
    consent: bool = Form(...),
    db: Session = Depends(get_db),
):
    """Recorded answer -> speech-to-text -> IELTS scoring. The attempt is saved to the database."""
    if not consent:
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
