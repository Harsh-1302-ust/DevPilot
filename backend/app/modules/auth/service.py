from datetime import datetime, timezone

from fastapi import HTTPException, status

from app.core.security import (
    consume_refresh_token,
    create_access_token,
    hash_password,
    issue_refresh_token,
    revoke_refresh_token,
    verify_password,
)
from app.modules.auth.schemas import TokenResponse, UserLogin, UserRegister
from app.modules.users.schemas import UserResponse
from app.modules.users.service import get_user_doc, to_response, user_collection


def register_user(data: UserRegister) -> UserResponse:
    col = user_collection()
    col.create_index("email", unique=True)
    if col.find_one({"email": data.email}):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )
    doc = {
        "name": data.name,
        "email": data.email,
        "password_hash": hash_password(data.password),
        # The very first account becomes the admin; everyone after is a normal user.
        "role": "admin" if col.count_documents({}) == 0 else "user",
        "created_at": datetime.now(timezone.utc),
    }
    result = col.insert_one(doc)
    doc["_id"] = result.inserted_id
    return to_response(doc)


def _tokens_for(user: dict) -> TokenResponse:
    user_id = str(user["_id"])
    access = create_access_token(
        {"sub": user_id, "email": user["email"], "role": user.get("role", "user")}
    )
    return TokenResponse(
        access_token=access,
        refresh_token=issue_refresh_token(user_id),
        user=to_response(user),
    )


def login_user(data: UserLogin) -> TokenResponse:
    user = user_collection().find_one({"email": data.email})
    if not user or not verify_password(data.password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    return _tokens_for(user)


def refresh_tokens(refresh_token: str) -> TokenResponse:
    """Exchange a refresh token for a new access + refresh pair (rotation)."""
    user_id = consume_refresh_token(refresh_token)
    return _tokens_for(get_user_doc(user_id))


def logout_user(refresh_token: str) -> dict:
    revoke_refresh_token(refresh_token)
    return {"detail": "Logged out"}
