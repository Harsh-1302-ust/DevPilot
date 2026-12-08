from tests.conftest import PASSWORD, make_user


def test_register_login_and_me(client):
    u = make_user(client, "Alice")
    r = client.get("/api/users/me", headers=u["headers"])
    assert r.status_code == 200
    assert r.json()["email"] == u["email"]
    assert "password_hash" not in r.json()


def test_duplicate_email_is_rejected(client):
    u = make_user(client)
    r = client.post("/api/auth/register", json={"name": "Again", "email": u["email"], "password": PASSWORD})
    assert r.status_code == 409


def test_validation_errors(client):
    r = client.post("/api/auth/register", json={"name": "A", "email": "not-an-email", "password": "x"})
    assert r.status_code == 422


def test_wrong_password_and_missing_token(client):
    u = make_user(client)
    r = client.post("/api/auth/login", json={"email": u["email"], "password": "wrong-password"})
    assert r.status_code == 401
    assert client.get("/api/users/me").status_code in (401, 403)
    assert client.get("/api/users/me", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_refresh_token_rotation_and_logout(client):
    u = make_user(client)
    r = client.post("/api/auth/refresh", json={"refresh_token": u["refresh_token"]})
    assert r.status_code == 200
    new_refresh = r.json()["refresh_token"]
    assert new_refresh != u["refresh_token"]
    # The old refresh token was used once and must not work again.
    assert client.post("/api/auth/refresh", json={"refresh_token": u["refresh_token"]}).status_code == 401
    # Logout revokes the current refresh token.
    assert client.post("/api/auth/logout", json={"refresh_token": new_refresh}).status_code == 200
    assert client.post("/api/auth/refresh", json={"refresh_token": new_refresh}).status_code == 401


def test_role_based_access(client):
    from app.core.database import get_db

    normal = make_user(client)
    get_db()["users"].update_one({"email": normal["email"]}, {"$set": {"role": "user"}})
    normal = {**normal, **_relogin(client, normal["email"])}
    assert client.get("/api/users", headers=normal["headers"]).status_code == 403

    admin = make_user(client)
    get_db()["users"].update_one({"email": admin["email"]}, {"$set": {"role": "admin"}})
    admin_headers = _relogin(client, admin["email"])["headers"]
    r = client.get("/api/users", headers=admin_headers)
    assert r.status_code == 200 and len(r.json()) >= 2
    # An admin can change someone's role.
    r = client.patch(f"/api/users/{normal['user']['id']}/role", headers=admin_headers, json={"role": "admin"})
    assert r.status_code == 200 and r.json()["role"] == "admin"


def _relogin(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    return {"headers": {"Authorization": f"Bearer {r.json()['access_token']}"}}
