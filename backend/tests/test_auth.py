"""Smoke test for the auth + users flow against a live local MongoDB.

Run from the backend/ directory:
    ../venv/Scripts/python.exe -m tests.test_auth
"""

from app.core.database import connect_db, get_db
from app.modules.auth.service import register_user, login_user
from app.modules.users.service import get_user_by_id, update_user, delete_user
from app.modules.auth.schemas import UserRegister, UserLogin

connect_db()
db = get_db()

# Start clean so the test is repeatable.
db["users"].delete_many({"email": "test@example.com"})

# Register -> now returns the created user (no token).
created = register_user(
    UserRegister(name="Test", email="test@example.com", password="test123456")
)
print("REGISTER OK -", created.name, created.email, "id:", created.id)

# Login -> returns a token + user.
logged_in = login_user(UserLogin(email="test@example.com", password="test123456"))
user_id = logged_in.user.id
print("LOGIN OK - token_length:", len(logged_in.access_token))

# Read.
print("GET OK -", get_user_by_id(user_id).name)

# Update.
print("UPDATE OK -", update_user(user_id, "Updated Name").name)

# Delete.
print("DELETE OK -", delete_user(user_id))

print("ALL TESTS PASSED")
