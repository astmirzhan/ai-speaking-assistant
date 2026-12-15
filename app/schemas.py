import re

from pydantic import BaseModel, field_validator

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
