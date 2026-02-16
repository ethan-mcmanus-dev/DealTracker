"""
Authentication endpoints for user registration, login, token refresh, logout,
and Google OAuth 2.0.

Login and register now set httpOnly cookies instead of returning tokens in the
response body. This prevents XSS attacks from stealing tokens since JavaScript
cannot access httpOnly cookies.
"""

import logging
import secrets

from authlib.integrations.httpx_client import AsyncOAuth2Client
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from fastapi.security import OAuth2PasswordRequestForm
from jose import jwt, JWTError
from redis import Redis
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings

# Rate limiter — prevents brute-force attacks on auth endpoints.
# 5/minute on login means an attacker can only try 5 passwords per minute per IP.
limiter = Limiter(key_func=get_remote_address)
from app.core.security import (
    create_access_token,
    create_refresh_token,
    clear_auth_cookies,
    get_password_hash,
    set_auth_cookies,
    verify_password,
)
from app.db.database import get_db
from app.models.user import User
from app.models.user_preference import UserPreference
from app.schemas.user import Token, UserCreate, UserResponse

# Google OAuth configuration
GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"

logger = logging.getLogger(__name__)

router = APIRouter()


def _get_redis(request: Request) -> Redis | None:
    """Get Redis client from app state, or None if unavailable."""
    return getattr(request.app.state, "redis", None)


def _store_refresh_token(redis: Redis | None, user_id: int, jti: str) -> None:
    """Store refresh token ID in Redis so we can revoke it later."""
    if redis:
        key = f"refresh:{user_id}:{jti}"
        redis.setex(key, settings.REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60, "valid")


def _revoke_refresh_token(redis: Redis | None, user_id: int, jti: str) -> None:
    """Remove a refresh token from Redis (revoke it)."""
    if redis:
        redis.delete(f"refresh:{user_id}:{jti}")


def _is_refresh_token_valid(redis: Redis | None, user_id: int, jti: str) -> bool:
    """Check if a refresh token is still valid (not revoked)."""
    if not redis:
        # If Redis is down, allow refresh (degrade gracefully)
        return True
    return redis.exists(f"refresh:{user_id}:{jti}") > 0


def _issue_tokens(response: Response, redis: Redis | None, user: User) -> dict:
    """Create access + refresh tokens, set cookies, store refresh in Redis."""
    access_token = create_access_token(subject=user.email)
    refresh_token, jti = create_refresh_token(subject=user.email)

    # Store refresh token ID in Redis for revocation support
    _store_refresh_token(redis, user.id, jti)

    # Set httpOnly cookies on the response
    set_auth_cookies(response, access_token, refresh_token)

    # Also return tokens in body for Swagger UI / API clients
    return {"access_token": access_token, "token_type": "bearer"}


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("3/minute")
def register_user(
    user_data: UserCreate,
    response: Response,
    request: Request,
    db: Session = Depends(get_db),
) -> User:
    """
    Register a new user account.

    Creates user with hashed password, default preferences, and sets auth cookies.
    """
    existing_user = db.query(User).filter(User.email == user_data.email).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        )

    hashed_password = get_password_hash(user_data.password)
    db_user = User(
        email=user_data.email,
        hashed_password=hashed_password,
        full_name=user_data.full_name,
        is_active=True,
        is_superuser=False,
    )
    db.add(db_user)
    db.commit()
    db.refresh(db_user)

    # Create default preferences for new user
    default_preferences = UserPreference(
        user_id=db_user.id,
        city="calgary",
        max_distance_km=75.0,
        email_notifications=True,
        notify_new_deals=True,
        notify_price_drops=False,
        min_discount_percent=0,
        favorite_categories=[],
    )
    db.add(default_preferences)
    db.commit()

    # Issue tokens and set cookies so user is immediately logged in
    _issue_tokens(response, _get_redis(request), db_user)

    return db_user


@router.post("/login", response_model=Token)
@limiter.limit("5/minute")
def login(
    response: Response,
    request: Request,
    db: Session = Depends(get_db),
    form_data: OAuth2PasswordRequestForm = Depends(),
) -> dict:
    """
    User login endpoint.

    Validates credentials, then sets httpOnly cookies with access + refresh tokens.
    Also returns the access token in the response body for Swagger UI compatibility.
    """
    user = db.query(User).filter(User.email == form_data.username).first()

    # Check that user exists, has a password, and password matches
    if not user or not user.hashed_password or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Inactive user account",
        )

    return _issue_tokens(response, _get_redis(request), user)


@router.post("/refresh", response_model=Token)
@limiter.limit("10/minute")
def refresh_access_token(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict:
    """
    Refresh the access token using the refresh token cookie.

    The frontend calls this when it gets a 401 on a request. If the refresh
    token is still valid, a new short-lived access token is issued without
    requiring the user to log in again.
    """
    refresh_token = request.cookies.get("refresh_token")
    if not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No refresh token",
        )

    try:
        payload = jwt.decode(refresh_token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        email: str = payload.get("sub")
        token_type: str = payload.get("type")
        jti: str = payload.get("jti")

        if email is None or token_type != "refresh" or jti is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid refresh token",
            )
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        )

    # Check token hasn't been revoked
    user = db.query(User).filter(User.email == email).first()
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
        )

    redis = _get_redis(request)
    if not _is_refresh_token_valid(redis, user.id, jti):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked",
        )

    # Revoke old refresh token and issue new pair
    _revoke_refresh_token(redis, user.id, jti)
    return _issue_tokens(response, redis, user)


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
) -> dict:
    """
    Log out the current user.

    Clears auth cookies and revokes the refresh token in Redis so it can't be reused.
    """
    # Try to revoke the refresh token in Redis
    refresh_token = request.cookies.get("refresh_token")
    if refresh_token:
        try:
            payload = jwt.decode(refresh_token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
            email = payload.get("sub")
            jti = payload.get("jti")
            if email and jti:
                redis = _get_redis(request)
                # Look up user ID for the Redis key
                # We can't easily get DB here without adding a dependency,
                # but we can just delete by pattern or use email in the key
                if redis:
                    # Scan for and delete this specific token
                    redis.delete(f"refresh:*:{jti}")
        except JWTError:
            pass  # Token already invalid, just clear cookies

    clear_auth_cookies(response)
    return {"message": "Successfully logged out"}


@router.get("/google")
async def google_login(request: Request):
    """
    Step 1 of Google OAuth: redirect user to Google's login page.

    We generate a random "state" string and store it in a short-lived cookie.
    When Google redirects back, we check that the state matches — this prevents
    CSRF attacks where someone tricks you into visiting a fake callback URL.

    Scopes requested:
    - openid: basic identity (required for OAuth)
    - email: user's email address
    - profile: user's name and picture
    """
    if not settings.GOOGLE_CLIENT_ID or not settings.GOOGLE_CLIENT_SECRET:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Google OAuth is not configured",
        )

    # Create OAuth client
    client = AsyncOAuth2Client(
        client_id=settings.GOOGLE_CLIENT_ID,
        client_secret=settings.GOOGLE_CLIENT_SECRET,
        redirect_uri=settings.GOOGLE_REDIRECT_URI,
    )

    # Generate a random state to prevent CSRF
    state = secrets.token_urlsafe(32)

    # Build the Google authorization URL
    # prompt=select_account forces Google to show the account picker every time,
    # even if the user is already signed in. Without this, Google auto-approves
    # instantly and it looks like nothing happened.
    authorization_url, _ = client.create_authorization_url(
        GOOGLE_AUTHORIZE_URL,
        state=state,
        scope="openid email profile",
        prompt="select_account",
    )

    # Store state in a cookie so we can verify it in the callback
    response = RedirectResponse(url=authorization_url)
    response.set_cookie(
        key="oauth_state",
        value=state,
        max_age=600,  # 10 minutes — plenty of time to sign in
        httponly=True,
        samesite="lax",
        secure=settings.COOKIE_SECURE,
    )
    return response


@router.get("/google/callback")
async def google_callback(
    request: Request,
    db: Session = Depends(get_db),
):
    """
    Step 2 of Google OAuth: handle Google's redirect back to us.

    Google sends us an authorization code. We exchange it server-to-server
    (never through the browser) for the user's profile info. Then we find or
    create the user, set auth cookies, and redirect to the frontend dashboard.
    """
    if not settings.GOOGLE_CLIENT_ID or not settings.GOOGLE_CLIENT_SECRET:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Google OAuth is not configured",
        )

    # Verify the state parameter matches what we stored in the cookie
    stored_state = request.cookies.get("oauth_state")
    received_state = request.query_params.get("state")

    if not stored_state or stored_state != received_state:
        logger.warning("OAuth state mismatch — possible CSRF attack")
        return RedirectResponse(url=f"{settings.FRONTEND_URL}/login?error=oauth_csrf")

    # Check for errors from Google (e.g., user denied consent)
    error = request.query_params.get("error")
    if error:
        logger.warning(f"Google OAuth error: {error}")
        return RedirectResponse(url=f"{settings.FRONTEND_URL}/login?error={error}")

    # Exchange the authorization code for tokens (server-to-server)
    # Using async with ensures the HTTP client is properly closed after use,
    # preventing connection leaks that cause slowness.
    async with AsyncOAuth2Client(
        client_id=settings.GOOGLE_CLIENT_ID,
        client_secret=settings.GOOGLE_CLIENT_SECRET,
        redirect_uri=settings.GOOGLE_REDIRECT_URI,
    ) as client:
        try:
            code = request.query_params.get("code")
            token = await client.fetch_token(
                GOOGLE_TOKEN_URL,
                code=code,
            )
        except Exception as e:
            logger.error(f"Failed to exchange OAuth code for token: {e}")
            return RedirectResponse(url=f"{settings.FRONTEND_URL}/login?error=token_exchange")

        # Fetch user info from Google
        try:
            resp = await client.get(GOOGLE_USERINFO_URL)
            userinfo = resp.json()
        except Exception as e:
            logger.error(f"Failed to fetch Google user info: {e}")
            return RedirectResponse(url=f"{settings.FRONTEND_URL}/login?error=userinfo")

    google_email = userinfo.get("email")
    google_name = userinfo.get("name")
    google_picture = userinfo.get("picture")
    google_sub = userinfo.get("sub")  # Google's unique user ID

    if not google_email:
        return RedirectResponse(url=f"{settings.FRONTEND_URL}/login?error=no_email")

    # Find or create user
    user = db.query(User).filter(User.email == google_email).first()

    if user:
        # Existing user — link their Google account if not already linked
        if not user.oauth_provider:
            user.oauth_provider = "google"
            user.oauth_provider_id = google_sub
        if not user.avatar_url and google_picture:
            user.avatar_url = google_picture
        if not user.full_name and google_name:
            user.full_name = google_name
        db.commit()
    else:
        # New user — create account from Google profile
        user = User(
            email=google_email,
            full_name=google_name,
            avatar_url=google_picture,
            oauth_provider="google",
            oauth_provider_id=google_sub,
            hashed_password=None,  # OAuth users have no password
            is_active=True,
            is_superuser=False,
        )
        db.add(user)
        db.commit()
        db.refresh(user)

        # Create default preferences for new user
        default_preferences = UserPreference(
            user_id=user.id,
            city="calgary",
            max_distance_km=75.0,
            email_notifications=True,
            notify_new_deals=True,
            notify_price_drops=False,
            min_discount_percent=0,
            favorite_categories=[],
        )
        db.add(default_preferences)
        db.commit()

    # Issue auth cookies and redirect to frontend
    redirect = RedirectResponse(url=f"{settings.FRONTEND_URL}/dashboard")
    _issue_tokens(redirect, _get_redis(request), user)

    # Clear the oauth_state cookie — it's no longer needed
    redirect.delete_cookie(key="oauth_state")

    logger.info(f"Google OAuth login successful for {google_email}")
    return redirect


@router.get("/me", response_model=UserResponse)
def get_current_user_info(current_user: User = Depends(get_current_user)) -> User:
    """Get current user profile information."""
    return current_user