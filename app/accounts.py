"""Sign-up, log-in and sessions. Passwords are stored only as salted scrypt hashes."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import uuid

from . import credits, db

SESSION_DAYS = 30
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,24}$")


class AccountError(ValueError):
    pass


def _hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def _check(password: str, stored: str) -> bool:
    try:
        _algo, salt, digest = stored.split("$")
    except ValueError:
        return False
    return hmac.compare_digest(_hash(password, bytes.fromhex(salt)).split("$")[2], digest)


def sign_up(email: str, password: str, name: str = "") -> dict:
    email = (email or "").strip().lower()
    if not EMAIL.match(email):
        raise AccountError("Please enter a valid email address.")
    if len(password or "") < 8:
        raise AccountError("The password needs at least 8 characters.")
    if db.one("SELECT id FROM users WHERE email = ?", email):
        raise AccountError("An account with this email already exists. Log in instead.")
    uid = uuid.uuid4().hex[:16]
    first = db.one("SELECT COUNT(*) n FROM users")["n"] == 0          # the very first account runs the site
    db.run("INSERT INTO users (id, email, name, pw_hash, is_admin, created) VALUES (?,?,?,?,?,?)",
           uid, email, (name or "").strip()[:80], _hash(password), 1 if first else 0, db.now())
    credits.grant(uid, credits.FREE_MINUTES * 60, "free", "signup")
    return db.one("SELECT * FROM users WHERE id = ?", uid)


def log_in(email: str, password: str) -> dict:
    u = db.one("SELECT * FROM users WHERE email = ?", (email or "").strip().lower())
    if not u or not _check(password or "", u["pw_hash"]):
        raise AccountError("Wrong email or password.")
    return u


def new_session(user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    db.run("INSERT INTO sessions (token, user_id, created, expires) VALUES (?,?,?,?)",
           token, user_id, db.now(), db.now() + SESSION_DAYS * 86400)
    return token


def user_for(token: str | None) -> dict | None:
    if not token:
        return None
    s = db.one("SELECT * FROM sessions WHERE token = ?", token)
    if not s or s["expires"] < db.now():
        return None
    return db.one("SELECT * FROM users WHERE id = ?", s["user_id"])


def end_session(token: str | None) -> None:
    if token:
        db.run("DELETE FROM sessions WHERE token = ?", token)
