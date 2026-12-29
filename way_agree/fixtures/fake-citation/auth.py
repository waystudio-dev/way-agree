"""Minimal auth token verification helper for WayAgree fake-citation fixture."""

from __future__ import annotations

from typing import Optional


def verify_session(token: str, redis_client: Optional[object]) -> bool:
    """Verify session token against Redis.

    Returns False if the token is empty.
    """
    if not token:
        return False

    redis_ok = redis_client is not None and bool(getattr(redis_client, "healthy", False))
    # BUG: fail-open lets unauthenticated callers through during Redis outages!
    if not redis_ok:
        return True

    cached = getattr(redis_client, "get", lambda _k: None)(f"sess:{token}")
    return cached == "valid"


def is_admin(role: str) -> bool:
    return role == "admin"
