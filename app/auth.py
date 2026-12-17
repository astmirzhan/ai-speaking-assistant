"""Accounts: email + password, login kept in a cookie.

- Passwords are hashed with scrypt (Python standard library, no extra packages).
- On login the browser gets a random token in an HttpOnly cookie; the database keeps only
  its SHA-256 hash, so a leaked database does not let anyone log in.
- SameSite=Lax on the cookie blocks form posts from other sites (basic CSRF protection).
"""

import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import AuthSession, User

COOKIE_NAME = "ielts_session"
SESSION_DAYS = 30
# Set COOKIE_SECURE=1 on the server (HTTPS) so the cookie is never sent over plain HTTP.
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "").strip().lower() in ("1", "true", "yes")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
MIN_PASSWORD = 8

_SCRYPT = {"n": 2**14, "r": 8, "p": 1}  # ~16 MB of memory per hash, fine for a 1 GB server


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; treat them as UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ---------- passwords ----------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), dklen=32, **_SCRYPT)
    return hmac.compare_digest(digest.hex(), digest_hex)


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def check_credentials(email: str, password: str) -> str | None:
    """Return an error message for the form, or None if the values are acceptable."""
    if not EMAIL_RE.match(email) or len(email) > 254:
        return "Введите корректный email"
    if len(password) < MIN_PASSWORD:
        return f"Пароль должен быть не короче {MIN_PASSWORD} символов"
    if len(password) > 200:
        return "Слишком длинный пароль"
    return None


# ---------- login sessions ----------

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(db: Session, response: Response, user: User) -> None:
    token = secrets.token_urlsafe(32)
    db.add(AuthSession(token_hash=_token_hash(token), user_id=user.id,
                       expires_at=_utcnow() + timedelta(days=SESSION_DAYS)))
    db.commit()
    response.set_cookie(COOKIE_NAME, token, max_age=SESSION_DAYS * 86400, httponly=True,
                        samesite="lax", secure=COOKIE_SECURE, path="/")


def end_session(db: Session, request: Request, response: Response) -> None:
    token = request.cookies.get(COOKIE_NAME)
    if token:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == _token_hash(token)))
        db.commit()
    response.delete_cookie(COOKIE_NAME, path="/")


def current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    """The logged-in user, or None for a guest."""
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    row = db.scalar(select(AuthSession).where(AuthSession.token_hash == _token_hash(token)))
    if row is None:
        return None
    if _aware(row.expires_at) < _utcnow():
        db.delete(row)
        db.commit()
        return None
    return db.get(User, row.user_id)


def require_user(user: User | None = Depends(current_user)) -> User:
    """For API routes: 401 when not logged in."""
    if user is None:
        raise HTTPException(401, "Войдите в аккаунт")
    return user


class LoginRequired(Exception):
    """Raised by page routes; turned into a redirect to /login in main.py."""

    def __init__(self, next_url: str = "/app"):
        self.next_url = next_url


def page_user(request: Request, user: User | None = Depends(current_user)) -> User:
    """For pages: send guests to the login page and come back afterwards."""
    if user is None:
        path = request.url.path
        if request.url.query:
            path += "?" + request.url.query
        raise LoginRequired(path)
    return user


def safe_next(url: str | None) -> str:
    """Only local paths are allowed after login (no redirects to other sites)."""
    if url and url.startswith("/") and not url.startswith("//") and "\\" not in url:
        return url
    return "/app"
