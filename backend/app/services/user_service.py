from datetime import datetime, timezone

from bson import ObjectId
from fastapi import HTTPException, status

from app.core.security import hash_password, verify_password, create_access_token
from app.db.mongodb import get_db
from app.schemas.user import UserRegister, UserLogin, UserResponse, TokenResponse


def _user_collection():
    return get_db()["users"]


def _to_response(user: dict) -> UserResponse:
    return UserResponse(
        id=str(user["_id"]),
        name=user["name"],
        email=user["email"],
    )


def register_user(data: UserRegister) -> TokenResponse:
    col = _user_collection()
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
    token = create_access_token({"sub": str(result.inserted_id), "email": data.email})
    return TokenResponse(access_token=token, user=_to_response(doc))


def login_user(data: UserLogin) -> TokenResponse:
    col = _user_collection()
    user = col.find_one({"email": data.email})
    if not user or not verify_password(data.password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    token = create_access_token({"sub": str(user["_id"]), "email": user["email"]})
    return TokenResponse(access_token=token, user=_to_response(user))


def get_user_by_id(user_id: str) -> UserResponse:
    col = _user_collection()
    user = col.find_one({"_id": ObjectId(user_id)})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return _to_response(user)


def update_user(user_id: str, name: str) -> UserResponse:
    col = _user_collection()
    result = col.find_one_and_update(
        {"_id": ObjectId(user_id)},
        {"$set": {"name": name, "updated_at": datetime.now(timezone.utc)}},
        return_document=True,
    )
    if not result:
        raise HTTPException(status_code=404, detail="User not found")
    return _to_response(result)


def delete_user(user_id: str) -> dict:
    col = _user_collection()
    result = col.delete_one({"_id": ObjectId(user_id)})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="User not found")
    return {"detail": "User deleted"}
