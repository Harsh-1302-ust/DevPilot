from fastapi import APIRouter

from app.modules.auth.schemas import (
    RefreshRequest,
    TokenResponse,
    UserLogin,
    UserRegister,
)
from app.modules.auth.service import (
    login_user,
    logout_user,
    refresh_tokens,
    register_user,
)
from app.modules.users.schemas import UserResponse

router = APIRouter(prefix="/api/auth", tags=["Auth"])


@router.post("/register", response_model=UserResponse, status_code=201)
def register(data: UserRegister):
    return register_user(data)


@router.post("/login", response_model=TokenResponse)
def login(data: UserLogin):
    return login_user(data)


@router.post("/refresh", response_model=TokenResponse)
def refresh(data: RefreshRequest):
    return refresh_tokens(data.refresh_token)


@router.post("/logout")
def logout(data: RefreshRequest):
    return logout_user(data.refresh_token)
