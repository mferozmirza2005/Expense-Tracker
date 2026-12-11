import pytest


AUTH_URL = "/api/v1/auth"


@pytest.mark.asyncio
async def test_register_user_success(client):
    response = await client.post(
        f"{AUTH_URL}/register",
        json={
            "email": "  NewUser@Example.com  ",
            "password": "StrongPass123!",
            "full_name": "New User",
            "base_currency": "PKR",
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert data["email"] == "newuser@example.com"
    assert data["full_name"] == "New User"
    assert data["base_currency"] == "PKR"
    assert "password_hash" not in data


@pytest.mark.asyncio
async def test_register_duplicate_email_returns_conflict(
    client,
    test_user,
):
    response = await client.post(
        f"{AUTH_URL}/register",
        json={
            "email": test_user.email,
            "password": "StrongPass123!",
            "full_name": "Duplicate User",
        },
    )

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_login_success(client, test_user):
    response = await client.post(
        f"{AUTH_URL}/login",
        json={
            "email": test_user.email,
            "password": "StrongPass123!",
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["access_token"]
    assert data["refresh_token"]
    assert data["token_type"] == "bearer"
    assert data["expires_in"] > 0


@pytest.mark.asyncio
async def test_login_invalid_password_returns_401(
    client,
    test_user,
):
    response = await client.post(
        f"{AUTH_URL}/login",
        json={
            "email": test_user.email,
            "password": "WrongPassword123!",
        },
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.asyncio
async def test_login_unknown_email_returns_401(client):
    response = await client.post(
        f"{AUTH_URL}/login",
        json={
            "email": "unknown@example.com",
            "password": "StrongPass123!",
        },
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_login_inactive_user_returns_403(
    client,
    user_factory,
):
    user = await user_factory(
        email="inactive@example.com",
        is_active=False,
    )

    response = await client.post(
        f"{AUTH_URL}/login",
        json={
            "email": user.email,
            "password": "StrongPass123!",
        },
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_refresh_token_success(client, test_user):
    login = await client.post(
        f"{AUTH_URL}/login",
        json={
            "email": test_user.email,
            "password": "StrongPass123!",
        },
    )
    assert login.status_code == 200

    old_refresh_token = login.json()["refresh_token"]

    response = await client.post(
        f"{AUTH_URL}/refresh",
        json={"refresh_token": old_refresh_token},
    )

    assert response.status_code == 200
    new_refresh_token = response.json()["refresh_token"]

    assert new_refresh_token
    assert new_refresh_token != old_refresh_token


@pytest.mark.asyncio
async def test_refresh_reuse_revokes_token_family(
    client,
    test_user,
):
    login = await client.post(
        f"{AUTH_URL}/login",
        json={
            "email": test_user.email,
            "password": "StrongPass123!",
        },
    )
    old_token = login.json()["refresh_token"]

    rotation = await client.post(
        f"{AUTH_URL}/refresh",
        json={"refresh_token": old_token},
    )
    assert rotation.status_code == 200

    replacement_token = rotation.json()["refresh_token"]

    second_login = await client.post(
        f"{AUTH_URL}/login",
        json={
            "email": test_user.email,
            "password": "StrongPass123!",
        },
    )
    assert second_login.status_code == 200
    other_family_token = second_login.json()["refresh_token"]

    reuse = await client.post(
        f"{AUTH_URL}/refresh",
        json={"refresh_token": old_token},
    )
    assert reuse.status_code == 401
    assert (
        "reuse detected"
        in reuse.json()["error"]["message"].lower()
    )

    replacement_attempt = await client.post(
        f"{AUTH_URL}/refresh",
        json={"refresh_token": replacement_token},
    )
    assert replacement_attempt.status_code == 401

    other_family_attempt = await client.post(
        f"{AUTH_URL}/refresh",
        json={"refresh_token": other_family_token},
    )
    assert other_family_attempt.status_code == 401


@pytest.mark.asyncio
async def test_refresh_unknown_token_returns_401(client):
    response = await client.post(
        f"{AUTH_URL}/refresh",
        json={"refresh_token": "unknown-refresh-token"},
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_logout_revokes_refresh_token(
    client,
    test_user,
):
    login = await client.post(
        f"{AUTH_URL}/login",
        json={
            "email": test_user.email,
            "password": "StrongPass123!",
        },
    )
    refresh_token = login.json()["refresh_token"]

    logout = await client.post(
        f"{AUTH_URL}/logout",
        json={"refresh_token": refresh_token},
    )

    assert logout.status_code == 204
    assert logout.content == b""

    refresh = await client.post(
        f"{AUTH_URL}/refresh",
        json={"refresh_token": refresh_token},
    )
    assert refresh.status_code == 401


@pytest.mark.asyncio
async def test_logout_unknown_token_is_successful(client):
    response = await client.post(
        f"{AUTH_URL}/logout",
        json={"refresh_token": "unknown-refresh-token"},
    )

    assert response.status_code == 204


@pytest.mark.asyncio
async def test_logout_already_revoked_token_is_successful(
    client,
    test_user,
):
    login = await client.post(
        f"{AUTH_URL}/login",
        json={
            "email": test_user.email,
            "password": "StrongPass123!",
        },
    )
    refresh_token = login.json()["refresh_token"]

    first = await client.post(
        f"{AUTH_URL}/logout",
        json={"refresh_token": refresh_token},
    )
    second = await client.post(
        f"{AUTH_URL}/logout",
        json={"refresh_token": refresh_token},
    )

    assert first.status_code == 204
    assert second.status_code == 204
