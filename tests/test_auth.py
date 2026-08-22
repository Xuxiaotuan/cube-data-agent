import pytest
from starlette.requests import Request

from app.auth import principal_from_request
from app.config import Settings


def request_with_headers(headers: list[tuple[bytes, bytes]]) -> Request:
    return Request({"type": "http", "headers": headers, "method": "POST", "path": "/"})


def test_development_allows_local_admin_fallback():
    principal = principal_from_request(
        request_with_headers([]), Settings(app_env="development")
    )
    assert principal.role == "admin"


def test_production_requires_explicit_identity():
    with pytest.raises(ValueError, match="identity is required"):
        principal_from_request(request_with_headers([]), Settings(app_env="production"))
