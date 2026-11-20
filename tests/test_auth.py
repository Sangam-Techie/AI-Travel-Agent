import uuid
from datetime import UTC, datetime, timedelta

import jwt

from src.api.config import settings
from src.auth.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)

EMAIL = "user@example.com"
PASSWORD = "correct-horse-battery"


# ---- security helpers (no HTTP) ----------------------------------------------------


def test_password_hash_is_not_the_password_and_verifies():
    hashed = hash_password(PASSWORD)

    assert hashed != PASSWORD
    assert hashed.startswith("$argon2id$")
    assert verify_password(PASSWORD, hashed) is True
    assert verify_password("wrong-password", hashed) is False
    assert verify_password(PASSWORD, "not-a-hash") is False


def test_token_round_trip():
    user_id = uuid.uuid4()

    assert decode_access_token(create_access_token(user_id)) == user_id


def test_expired_tampered_and_foreign_tokens_are_rejected():
    user_id = str(uuid.uuid4())
    past = datetime.now(UTC) - timedelta(minutes=5)

    expired = jwt.encode({"sub": user_id, "exp": past}, settings.jwt_secret, algorithm="HS256")
    wrong_key = jwt.encode(
        {"sub": user_id, "exp": datetime.now(UTC) + timedelta(minutes=5)}, "x" * 40, algorithm="HS256"
    )
    good = create_access_token(uuid.UUID(user_id))
    tampered = good[:-3] + ("aaa" if not good.endswith("aaa") else "bbb")

    assert decode_access_token(expired) is None
    assert decode_access_token(wrong_key) is None
    assert decode_access_token(tampered) is None
    assert decode_access_token("garbage") is None


# ---- HTTP endpoints ----------------------------------------------------------------


async def test_register_returns_user_without_password_hash(client):
    response = await client.post("/auth/register", json={"email": EMAIL, "password": PASSWORD})

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == EMAIL
    assert "password" not in body and "password_hash" not in body


async def test_register_normalises_email_case_and_rejects_duplicates(client):
    await client.post("/auth/register", json={"email": "User@Example.com", "password": PASSWORD})

    again = await client.post("/auth/register", json={"email": "user@example.com", "password": PASSWORD})

    assert again.status_code == 409


async def test_register_validates_input(client):
    short = await client.post("/auth/register", json={"email": EMAIL, "password": "short"})
    bad_email = await client.post("/auth/register", json={"email": "nope", "password": PASSWORD})

    assert short.status_code == 422
    assert bad_email.status_code == 422


async def test_login_success_returns_a_bearer_token(client):
    await client.post("/auth/register", json={"email": EMAIL, "password": PASSWORD})

    response = await client.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})

    assert response.status_code == 200
    assert response.json()["token_type"] == "bearer"
    assert decode_access_token(response.json()["access_token"]) is not None


async def test_login_failures_are_indistinguishable(client):
    await client.post("/auth/register", json={"email": EMAIL, "password": PASSWORD})

    wrong_password = await client.post("/auth/login", json={"email": EMAIL, "password": "nope-nope-nope"})
    unknown_email = await client.post(
        "/auth/login", json={"email": "ghost@example.com", "password": PASSWORD}
    )

    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()


async def test_me_requires_a_valid_token(client, make_user):
    headers = await make_user()

    ok = await client.get("/auth/me", headers=headers)
    missing = await client.get("/auth/me")
    forged = await client.get("/auth/me", headers={"Authorization": "Bearer not-a-token"})

    assert ok.status_code == 200
    assert ok.json()["email"] == EMAIL
    assert missing.status_code == 401
    assert forged.status_code == 401


async def test_token_for_a_deleted_user_is_rejected(client):
    ghost_token = create_access_token(uuid.uuid4())  # valid signature, but no such user

    response = await client.get("/auth/me", headers={"Authorization": f"Bearer {ghost_token}"})

    assert response.status_code == 401
