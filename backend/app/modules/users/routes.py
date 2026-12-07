from fastapi import APIRouter, Depends

from app.core.security import get_current_user
from app.modules.users.schemas import UserResponse, UserUpdate
from app.modules.users.service import get_user_by_id, update_user, delete_user

router = APIRouter(prefix="/api/users", tags=["Users"])


@router.get("/me", response_model=UserResponse)
def read_current_user(current_user: dict = Depends(get_current_user)):
    return get_user_by_id(current_user["user_id"])


@router.put("/me", response_model=UserResponse)
def update_current_user(
    data: UserUpdate, current_user: dict = Depends(get_current_user)
):
    if data.name is None:
        return get_user_by_id(current_user["user_id"])
    return update_user(current_user["user_id"], data.name)


@router.delete("/me")
def delete_current_user(current_user: dict = Depends(get_current_user)):
    return delete_user(current_user["user_id"])
