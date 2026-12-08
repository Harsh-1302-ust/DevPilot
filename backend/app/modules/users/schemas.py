from pydantic import BaseModel, Field


class UserResponse(BaseModel):
    """Public view of a user — never includes the password hash."""

    id: str
    name: str
    email: str
    role: str = "user"


class UserUpdate(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=100)


class RoleUpdate(BaseModel):
    role: str = Field(..., pattern="^(user|admin)$")
