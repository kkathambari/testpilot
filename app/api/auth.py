"""Local bearer token authentication dependency for private loopback endpoints (NFR-02)."""

from __future__ import annotations

import hmac

from fastapi import Depends, Header

from app.config import Settings, get_settings
from app.domain.enums import UnauthorizedError


def require_token(
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> str:
    expected = settings.get_or_create_token()
    if not authorization or not authorization.startswith("Bearer "):
        raise UnauthorizedError("Missing or malformed local bearer token.")
    provided = authorization[len("Bearer ") :].strip()
    if not hmac.compare_digest(provided, expected):
        raise UnauthorizedError("Invalid local bearer token.")
    return provided
