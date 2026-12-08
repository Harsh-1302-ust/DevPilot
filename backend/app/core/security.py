"""Passwords, access tokens (JWT), refresh tokens, and role checks.

- Access token: short-lived JWT carrying the user id, email and role.
- Refresh token: long random string. Only its SHA-256 hash is stored in MongoDB,
  so a database leak does not reveal usable tokens. It is rotated on every use
  and deleted on logout (that is the revocation strategy).
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt

from app.core.config import settings
from app.core.database import get_db

bearer_scheme = HTTPBearer()

# bcrypt operates on bytes and rejects inputs longer than 72 bytes.
# We cap at 72 bytes so a long password never raises at hashing time.
_BCRYPT_MAX_BYTES = 72


def hash_password(password: str) -> str:
    pw = password.encode("utf-8")[:_BCRYPT_MAX_BYTES]
    return bcrypt.hashpw(pw, bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    pw = plain.encode("utf-8")[:_BCRYPT_MAX_BYTES]
    return bcrypt.checkpw(pw, hashed.encode("utf-8"))


def create_access_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.jwt_access_token_expire_minutes
    )
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


# --------------------------------------------------------------------------- #
# refresh tokens
# --------------------------------------------------------------------------- #
def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_refresh_token(user_id: str) -> str:
    token = secrets.token_urlsafe(48)
    get_db()["refresh_tokens"].insert_one(
        {
            "user_id": user_id,
            "token_hash": _hash_token(token),
            "expires_at": datetime.now(timezone.utc)
            + timedelta(days=settings.refresh_token_expire_days),
            "created_at": datetime.now(timezone.utc),
        }
    )
    return token


def consume_refresh_token(token: str) -> str:
    """Validate and delete a refresh token (rotation). Returns its user id."""
    doc = get_db()["refresh_tokens"].find_one_and_delete({"token_hash": _hash_token(token)})
    if not doc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid refresh token")
    expires_at = doc["expires_at"]
    if expires_at.tzinfo is None:  # MongoDB returns naive UTC datetimes
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Refresh token expired")
    return doc["user_id"]


def revoke_refresh_token(token: str) -> None:
    get_db()["refresh_tokens"].delete_one({"token_hash": _hash_token(token)})


def revoke_all_refresh_tokens(user_id: str) -> None:
    get_db()["refresh_tokens"].delete_many({"user_id": user_id})


# --------------------------------------------------------------------------- #
# request dependencies
# --------------------------------------------------------------------------- #
def decode_access_token(token: str) -> dict:
    try:
        payload = jwt.decode(
            token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]
        )
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )
    user_id: str | None = payload.get("sub")
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
        )
    return {
        "user_id": user_id,
        "email": payload.get("email", ""),
        "role": payload.get("role", "user"),
    }


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> dict:
    return decode_access_token(credentials.credentials)


def require_role(*roles: str):
    """Dependency factory: allow the request only if the user has one of the roles."""

    def checker(current_user: dict = Depends(get_current_user)) -> dict:
        if current_user["role"] not in roles:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "You do not have permission for this action"
            )
        return current_user

    return checker
