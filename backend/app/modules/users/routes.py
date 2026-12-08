from fastapi import APIRouter, Depends

from app.core.security import get_current_user, require_role
from app.modules.users.schemas import RoleUpdate, UserResponse, UserUpdate
from app.modules.users.service import (
    delete_user,
    get_user_by_id,
    list_users,
    set_role,
    update_user,
)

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


# Admin-only endpoints (role-based access control).
@router.get("", response_model=list[UserResponse])
def list_all_users(_: dict = Depends(require_role("admin"))):
    return list_users()


@router.patch("/{user_id}/role", response_model=UserResponse)
def change_user_role(
    user_id: str, data: RoleUpdate, _: dict = Depends(require_role("admin"))
):
    return set_role(user_id, data.role)
