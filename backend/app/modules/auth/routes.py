from fastapi import APIRouter

from app.modules.auth.schemas import UserRegister, UserLogin, TokenResponse
from app.modules.users.schemas import UserResponse
from app.modules.auth.service import register_user, login_user

router = APIRouter(prefix="/api/auth", tags=["Auth"])


@router.post("/register", response_model=UserResponse, status_code=201)
def register(data: UserRegister):
    return register_user(data)


@router.post("/login", response_model=TokenResponse)
def login(data: UserLogin):
    return login_user(data)
