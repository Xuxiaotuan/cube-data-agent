from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Request

from app.config import Settings, get_settings


@dataclass(frozen=True)
class Principal:
    role: str
    region: str | None
    subject: str | None = None
    tenant: str | None = None
    scopes: frozenset[str] = frozenset()


def _normalize_region(value: object) -> str | None:
    if value is None:
        return None
    region = str(value).strip()
    if not region:
        return None
    return {"south": "华南", "east": "华东", "north": "华北", "west": "西部"}.get(
        region,
        region,
    )


def _validate_role_region(role: object, region: object) -> tuple[str, str | None]:
    normalized_role = str(role or "").strip()
    normalized_region = _normalize_region(region)
    if normalized_role == "regional_manager" and not normalized_region:
        raise ValueError("region is required for regional_manager")
    if normalized_role not in {"admin", "regional_manager"}:
        raise ValueError("unsupported role")
    return normalized_role, normalized_region


def _scopes_from_claims(claims: dict) -> frozenset[str]:
    raw = claims.get("scope", claims.get("scopes", []))
    if isinstance(raw, str):
        return frozenset(item for item in raw.split() if item)
    if isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        return frozenset(item.strip() for item in raw if item.strip())
    raise ValueError("identity token scopes are invalid")


def _principal_from_bearer(token: str, settings: Settings) -> Principal:
    if not (
        settings.identity_jwt_secret
        and settings.identity_jwt_issuer
        and settings.identity_jwt_audience
    ):
        raise ValueError("identity verifier is not configured")
    try:
        claims = jwt.decode(
            token,
            settings.identity_jwt_secret,
            algorithms=["HS256"],
            issuer=settings.identity_jwt_issuer,
            audience=settings.identity_jwt_audience,
            options={"require": ["exp", "iat"]},
        )
    except jwt.PyJWTError as exc:
        raise ValueError("identity token is invalid") from exc

    subject = claims.get("sub")
    tenant = claims.get("tenant")
    if not isinstance(subject, str) or not subject.strip() or not isinstance(tenant, str) or not tenant.strip():
        raise ValueError("stable subject and tenant are required")
    role, region = _validate_role_region(claims.get("role"), claims.get("region"))
    return Principal(
        role=role,
        region=region,
        subject=subject.strip(),
        tenant=tenant.strip(),
        scopes=_scopes_from_claims(claims),
    )


def principal_from_request(request: Request, settings: Settings | None = None) -> Principal:
    settings = settings or get_settings()
    authorization = request.headers.get("authorization", "")
    if authorization:
        scheme, separator, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not separator or not token.strip():
            raise ValueError("bearer identity is invalid")
        return _principal_from_bearer(token.strip(), settings)
    if not settings.allow_dev_admin:
        raise ValueError("bearer identity is required outside development")

    role = request.headers.get("x-role")
    if role is None:
        role = "admin"
    role, region = _validate_role_region(role, request.headers.get("x-region"))
    scopes = frozenset(
        item.strip() for item in request.headers.get("x-scopes", "").split(",") if item.strip()
    )
    return Principal(
        role=role,
        region=region,
        subject=request.headers.get("x-subject"),
        tenant=request.headers.get("x-tenant"),
        scopes=scopes,
    )


def create_cube_token(settings: Settings, principal: Principal) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": principal.subject or "development-cube-data-agent",
        "tenant": principal.tenant,
        "role": principal.role,
        "region": principal.region,
        "scopes": sorted(principal.scopes),
        "iat": now,
        "exp": now + timedelta(seconds=settings.cube_token_ttl_seconds),
    }
    return jwt.encode(payload, settings.cube_api_secret, algorithm="HS256")
