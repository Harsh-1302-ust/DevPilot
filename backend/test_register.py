from app.db.mongodb import connect_db, get_db

connect_db()
db = get_db()

# Clean up any previous test data
db["users"].delete_many({"email": "test@example.com"})

from app.services.user_service import register_user, get_user_by_id, update_user, delete_user, login_user
from app.schemas.user import UserRegister, UserLogin

# Test Register
try:
    r = register_user(UserRegister(name="Test", email="test@example.com", password="test123456"))
    print("REGISTER OK - user:", r.user.name, r.user.email, "token_length:", len(r.access_token))
except Exception as e:
    print("REGISTER ERROR:", type(e).__name__, e)

# Test Login
try:
    r = login_user(UserLogin(email="test@example.com", password="test123456"))
    user_id = r.user.id
    print("LOGIN OK - user:", r.user.name, r.user.email)
except Exception as e:
    print("LOGIN ERROR:", type(e).__name__, e)
    user_id = None

# Test Get User
if user_id:
    try:
        u = get_user_by_id(user_id)
        print("GET OK - user:", u.name, u.email)
    except Exception as e:
        print("GET ERROR:", type(e).__name__, e)

    # Test Update User
    try:
        u = update_user(user_id, "Updated Name")
        print("UPDATE OK - name:", u.name)
    except Exception as e:
        print("UPDATE ERROR:", type(e).__name__, e)

    # Test Delete User
    try:
        d = delete_user(user_id)
        print("DELETE OK -", d)
    except Exception as e:
        print("DELETE ERROR:", type(e).__name__, e)

print("ALL TESTS DONE")
