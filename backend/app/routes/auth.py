from fastapi import APIRouter

from app.schemas.user import UserRegister, UserLogin, TokenResponse
from app.services.user_service import register_user, login_user

router = APIRouter(prefix="/api/auth", tags=["Auth"])


@router.post("/register", response_model=TokenResponse, status_code=201)
def register(data: UserRegister):
    return register_user(data)


@router.post("/login", response_model=TokenResponse)
def login(data: UserLogin):
    return login_user(data)
