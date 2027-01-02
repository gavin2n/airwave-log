from __future__ import annotations

import os
import secrets
from fastapi import Header, HTTPException, status


def get_api_token() -> str:
    return os.environ.get("AIRWAVE_API_TOKEN", "").strip()


def require_sync_auth(authorization: str | None = Header(default=None)) -> None:
    expected = get_api_token()
    if not expected:
        return
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Bearer token for sync endpoint",
        )
    provided = authorization.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Bearer token",
        )
