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


def principal_from_request(request: Request, settings: Settings | None = None) -> Principal:
    settings = settings or get_settings()
    role = request.headers.get("x-role")
    if role is None:
        if not settings.allow_dev_admin:
            raise ValueError("identity is required outside development")
        role = "admin"
    region = request.headers.get("x-region")
    region = {"south": "华南", "east": "华东", "north": "华北", "west": "西部"}.get(region, region)
    if role == "regional_manager" and not region:
        raise ValueError("x-region is required for regional_manager")
    if role not in {"admin", "regional_manager"}:
        raise ValueError("unsupported role")
    return Principal(role=role, region=region)


def create_cube_token(settings: Settings, principal: Principal) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": "cube-data-agent",
        "role": principal.role,
        "region": principal.region,
        "iat": now,
        "exp": now + timedelta(seconds=settings.cube_token_ttl_seconds),
    }
    return jwt.encode(payload, settings.cube_api_secret, algorithm="HS256")
