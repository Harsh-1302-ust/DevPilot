from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException, status

from app.core.database import get_db
from app.core.security import revoke_all_refresh_tokens
from app.modules.users.schemas import UserResponse


def user_collection():
    return get_db()["users"]


def to_response(user: dict) -> UserResponse:
    return UserResponse(
        id=str(user["_id"]),
        name=user["name"],
        email=user["email"],
        role=user.get("role", "user"),
    )


def _oid(user_id: str) -> ObjectId:
    try:
        return ObjectId(user_id)
    except (InvalidId, TypeError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")


def get_user_doc(user_id: str) -> dict:
    user = user_collection().find_one({"_id": _oid(user_id)})
    if not user:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    return user


def get_user_by_id(user_id: str) -> UserResponse:
    return to_response(get_user_doc(user_id))


def list_users() -> list[UserResponse]:
    return [to_response(u) for u in user_collection().find().sort("created_at", 1)]


def update_user(user_id: str, name: str) -> UserResponse:
    result = user_collection().find_one_and_update(
        {"_id": _oid(user_id)},
        {"$set": {"name": name, "updated_at": datetime.now(timezone.utc)}},
        return_document=True,
    )
    if not result:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    return to_response(result)


def set_role(user_id: str, role: str) -> UserResponse:
    result = user_collection().find_one_and_update(
        {"_id": _oid(user_id)}, {"$set": {"role": role}}, return_document=True
    )
    if not result:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    return to_response(result)


def delete_user(user_id: str) -> dict:
    result = user_collection().delete_one({"_id": _oid(user_id)})
    if result.deleted_count == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    revoke_all_refresh_tokens(user_id)
    return {"detail": "User deleted"}
