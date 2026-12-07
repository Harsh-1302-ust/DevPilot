from datetime import datetime, timezone

from fastapi import HTTPException, status

from app.core.security import hash_password, verify_password, create_access_token
from app.modules.auth.schemas import UserRegister, UserLogin, TokenResponse
from app.modules.users.schemas import UserResponse
from app.modules.users.service import user_collection, to_response


def register_user(data: UserRegister) -> UserResponse:
    col = user_collection()
    if col.find_one({"email": data.email}):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )
    doc = {
        "name": data.name,
        "email": data.email,
        "password_hash": hash_password(data.password),
        "created_at": datetime.now(timezone.utc),
    }
    result = col.insert_one(doc)
    doc["_id"] = result.inserted_id
    return to_response(doc)


def login_user(data: UserLogin) -> TokenResponse:
    col = user_collection()
    user = col.find_one({"email": data.email})
    if not user or not verify_password(data.password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    token = create_access_token({"sub": str(user["_id"]), "email": user["email"]})
    return TokenResponse(access_token=token, user=to_response(user))
