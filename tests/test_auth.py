import warnings
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from jwt.warnings import InsecureKeyLengthWarning
from starlette.requests import Request

from app.auth import Principal, create_cube_token, principal_from_request
from app.config import Settings


def request_with_headers(headers: list[tuple[bytes, bytes]]) -> Request:
    return Request({"type": "http", "headers": headers, "method": "POST", "path": "/"})


def test_development_allows_local_admin_fallback():
    principal = principal_from_request(
        request_with_headers([]), Settings(app_env="development")
    )
    assert principal.role == "admin"


def test_production_requires_explicit_identity():
    with pytest.raises(ValueError, match="bearer identity is required"):
        principal_from_request(request_with_headers([]), Settings(app_env="production"))


def test_production_rejects_unsigned_identity_headers():
    request = request_with_headers(
        [
            (b"x-role", b"admin"),
            (b"x-subject", b"spoofed-user"),
            (b"x-tenant", b"spoofed-tenant"),
        ]
    )

    with pytest.raises(ValueError, match="bearer identity is required"):
        principal_from_request(request, Settings(app_env="production"))


def test_production_verifies_bearer_identity_and_ignores_spoofed_headers():
    settings = Settings(
        app_env="production",
        identity_jwt_secret="identity-test-secret-32-bytes-long",
        identity_jwt_issuer="https://identity.example.test",
        identity_jwt_audience="cube-data-agent",
    )
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "sub": "user-42",
            "tenant": "tenant-a",
            "role": "regional_manager",
            "region": "south",
            "scope": "ontology:read action:confirm",
            "iss": settings.identity_jwt_issuer,
            "aud": settings.identity_jwt_audience,
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        settings.identity_jwt_secret,
        algorithm="HS256",
    )
    request = request_with_headers(
        [
            (b"authorization", f"Bearer {token}".encode()),
            (b"x-role", b"admin"),
            (b"x-subject", b"spoofed-user"),
        ]
    )

    principal = principal_from_request(request, settings)

    assert principal.subject == "user-42"
    assert principal.tenant == "tenant-a"
    assert principal.role == "regional_manager"
    assert principal.region == "华南"
    assert principal.scopes == frozenset({"ontology:read", "action:confirm"})


def test_production_rejects_token_without_stable_subject_or_tenant():
    settings = Settings(
        app_env="production",
        identity_jwt_secret="identity-test-secret-32-bytes-long",
        identity_jwt_issuer="https://identity.example.test",
        identity_jwt_audience="cube-data-agent",
    )
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "role": "admin",
            "iss": settings.identity_jwt_issuer,
            "aud": settings.identity_jwt_audience,
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        settings.identity_jwt_secret,
        algorithm="HS256",
    )

    with pytest.raises(ValueError, match="stable subject and tenant are required"):
        principal_from_request(
            request_with_headers([(b"authorization", f"Bearer {token}".encode())]),
            settings,
        )


def test_default_cube_secret_creates_token_without_key_length_warning():
    settings = Settings(_env_file=None)

    with warnings.catch_warnings():
        warnings.simplefilter("error", InsecureKeyLengthWarning)
        token = create_cube_token(settings, Principal(role="admin", region=None))

    assert token


def test_cube_token_propagates_the_verified_subject_tenant_and_scopes():
    settings = Settings(_env_file=None)
    principal = Principal(
        role="regional_manager",
        region="华南",
        subject="user-42",
        tenant="tenant-a",
        scopes=frozenset({"ontology:read", "action:confirm"}),
    )

    token = create_cube_token(settings, principal)
    payload = jwt.decode(token, settings.cube_api_secret, algorithms=["HS256"])

    assert payload["sub"] == "user-42"
    assert payload["tenant"] == "tenant-a"
    assert payload["scopes"] == ["action:confirm", "ontology:read"]
