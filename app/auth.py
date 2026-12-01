"""Deliberately lightweight auth: seeded users + HMAC-signed bearer tokens.

There are no passwords. A reviewer picks a seeded user and receives a signed token.
This keeps the sharing flow demonstrable without building a real identity system,
while still making the server (not the client) the source of truth for "who am I".
"""
import hashlib
import hmac
import os

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from .db import get_db
from .models import User

SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-change-me")


def _sign(user_id: int) -> str:
    return hmac.new(SECRET_KEY.encode(), str(user_id).encode(), hashlib.sha256).hexdigest()


def issue_token(user_id: int) -> str:
    return f"{user_id}.{_sign(user_id)}"


def parse_token(token: str) -> int | None:
    try:
        raw_id, signature = token.split(".", 1)
        user_id = int(raw_id)
    except ValueError:
        return None
    return user_id if hmac.compare_digest(signature, _sign(user_id)) else None


def current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    if not authorization or not authorization.startswith("Bearer "):
        raise unauthorized
    user_id = parse_token(authorization.removeprefix("Bearer ").strip())
    if user_id is None:
        raise unauthorized
    user = db.get(User, user_id)
    if user is None:
        raise unauthorized
    return user
