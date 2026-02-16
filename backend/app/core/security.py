"""
Security utilities for authentication and authorization.

Handles password hashing, JWT token generation (access + refresh), and cookie management.
"""

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Response
from jose import jwt
from passlib.context import CryptContext

from app.core.config import settings

logger = logging.getLogger(__name__)


def _create_password_context() -> CryptContext:
    """Create password hashing context with bcrypt."""
    try:
        context = CryptContext(schemes=["bcrypt"], deprecated="auto")
        test_hash = context.hash("test")
        context.verify("test", test_hash)
        logger.info("Password hashing initialized successfully with bcrypt")
        return context
    except Exception as e:
        logger.error(f"Failed to initialize bcrypt password hashing: {e}")
        raise RuntimeError(f"Password hashing initialization failed: {e}")


pwd_context = _create_password_context()


def create_access_token(subject: str | Any, expires_delta: timedelta | None = None) -> str:
    """
    Generate a short-lived JWT access token (default: 15 minutes).

    This token is stored in an httpOnly cookie and used for authenticating requests.
    Short expiry limits the damage if a token is somehow leaked.
    """
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(
            minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
        )

    to_encode = {
        "exp": expire,
        "sub": str(subject),
        "type": "access",
    }
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def create_refresh_token(subject: str | Any) -> tuple[str, str]:
    """
    Generate a longer-lived refresh token (default: 7 days).

    Returns (encoded_token, jti) where jti is a unique token ID used as the
    Redis key so we can revoke individual refresh tokens on logout.
    """
    expire = datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    jti = str(uuid.uuid4())

    to_encode = {
        "exp": expire,
        "sub": str(subject),
        "type": "refresh",
        "jti": jti,
    }
    token = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return token, jti


def set_auth_cookies(response: Response, access_token: str, refresh_token: str) -> None:
    """
    Set access and refresh tokens as httpOnly cookies on the response.

    httpOnly=True  -> JavaScript cannot read these cookies (prevents XSS token theft)
    secure=False   -> Set to True in production (only send over HTTPS)
    samesite="lax" -> Cookie sent on same-site requests and top-level navigations,
                      but NOT on cross-site POST requests (CSRF protection)
    """
    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
        domain=settings.COOKIE_DOMAIN,
        path="/",
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
        domain=settings.COOKIE_DOMAIN,
        path="/",
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
    )


def clear_auth_cookies(response: Response) -> None:
    """Remove auth cookies by setting them to expire immediately."""
    response.delete_cookie(key="access_token", path="/", domain=settings.COOKIE_DOMAIN)
    response.delete_cookie(key="refresh_token", path="/", domain=settings.COOKIE_DOMAIN)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain password against its hash."""
    try:
        return pwd_context.verify(plain_password, hashed_password)
    except Exception as e:
        logger.error(f"Password verification failed: {e}")
        return False


def get_password_hash(password: str) -> str:
    """
    Hash a password for secure storage.

    Raises ValueError if password exceeds bcrypt 72-byte limit.
    """
    password_bytes = password.encode('utf-8')
    if len(password_bytes) > 72:
        raise ValueError(
            f"Password is {len(password_bytes)} bytes, but bcrypt maximum is 72 bytes."
        )

    try:
        return pwd_context.hash(password)
    except Exception as e:
        logger.error(f"Password hashing failed: {e}")
        raise RuntimeError(f"Failed to hash password: {e}")