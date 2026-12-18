import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}$")
TELEGRAM_RE = re.compile(r"^@[A-Za-z0-9_]{5,32}$")
PHONE_RE = re.compile(r"^\+?\d{10,15}$")


class SignupIn(BaseModel):
    name: str
    contact: str  # phone, @telegram or email

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not 2 <= len(v) <= 100:
            raise ValueError("Введите имя (от 2 до 100 символов)")
        return v

    @field_validator("contact")
    @classmethod
    def check_contact(cls, v: str) -> str:
        v = v.strip()
        phone = re.sub(r"[\s\-()]", "", v)
        if PHONE_RE.match(phone):
            return phone
        if TELEGRAM_RE.match(v) or EMAIL_RE.match(v):
            return v
        raise ValueError("Укажите телефон, @telegram или email")


class WordTimingIn(BaseModel):
    word: str = Field(max_length=100)
    start: float = Field(ge=0, le=120)
    end: float = Field(ge=0, le=120)


class SessionAnswerIn(BaseModel):
    question_id: str = Field(max_length=20)
    transcript: str = Field(default="", max_length=20000)  # empty only when audio_ref is set
    audio_ref: str | None = Field(default=None, max_length=32)  # recording kept on the server (queue)
    metrics: dict = Field(default_factory=dict)
    word_timings: list[WordTimingIn] = Field(default_factory=list, max_length=2000)


class SessionAnalysisIn(BaseModel):
    mode: Literal["part", "full"]
    part: int | None = None
    answers: list[SessionAnswerIn] = Field(min_length=1, max_length=9)
