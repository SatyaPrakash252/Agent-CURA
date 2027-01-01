"""
Project Cura - JWT Authentication & Password Middleware.

Provides bcrypt password hashing, 60-minute JWT access tokens with org_id claims,
opaque refresh token generation/hashing, role checks, and first-run admin bootstrap.
"""

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from passlib.context import CryptContext
from passlib.exc import UnknownHashError

from app.config import DEFAULT_ORG_ID, get_settings
from app.core.logging import bind_log_context
from app.models.database import create_user, get_user_by_username

logger = logging.getLogger(__name__)

_security = HTTPBearer(auto_error=False)

# Note: bcrypt silently truncates passwords beyond 72 bytes (or raises on >=4.1);
# schemas validate len(password.encode("utf-8")) <= 72 before calling hash_password.
_pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    """Hash a password with bcrypt."""
    return _pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    if not hashed:
        return False
    try:
        return _pwd_context.verify(plain, hashed)
    except (UnknownHashError, ValueError):
        return False


def hash_refresh_token(raw_token: str) -> str:
    """Compute a deterministic SHA-256 hex digest of an opaque 256-bit refresh token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_refresh_token() -> tuple[str, str]:
    """Generate a 32-byte random refresh token and return (raw_token, token_hash)."""
    raw_token = secrets.token_urlsafe(32)
    return raw_token, hash_refresh_token(raw_token)


def create_access_token(data: dict) -> str:
    """Create a JWT access token with expiry and org_id claim."""
    settings = get_settings()
    now = datetime.now(UTC)
    expire = now + timedelta(minutes=settings.JWT_EXPIRY_MINUTES)
    payload = {
        **data,
        "org_id": str(data.get("org_id") or DEFAULT_ORG_ID),
        "exp": expire,
        "iat": now,
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> dict | None:
    """Decode and verify a JWT token. Returns payload or None."""
    settings = get_settings()
    try:
        return jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
    except jwt.ExpiredSignatureError:
        logger.warning("Token expired")
        return None
    except jwt.InvalidTokenError as e:
        logger.warning("Invalid token: %s", e)
        return None


async def get_current_user_allow_password_change(
    credentials: HTTPAuthorizationCredentials | None = Depends(_security),
) -> dict:
    """
    FastAPI dependency to extract and verify the current user from JWT,
    allowing accounts with must_change_password=True (for /me and /change-password).
    """
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_token(credentials.credentials)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    username = payload.get("sub")
    if not username:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = await get_user_by_username(username)
    if user is None or not user.get("is_active", True):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
            headers={"WWW-Authenticate": "Bearer"},
        )

    resolved_org = str(user.get("org_id") or payload.get("org_id") or DEFAULT_ORG_ID)
    bind_log_context(user_id=str(user.get("username") or username), org_id=resolved_org)
    return {
        **user,
        "org_id": resolved_org,
        "must_change_password": bool(user.get("must_change_password", False)),
    }


async def get_current_user(
    user: dict = Depends(get_current_user_allow_password_change),
) -> dict:
    """
    FastAPI dependency enforcing authenticated active user and completed
    initial password change.
    """
    if user.get("must_change_password"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password change required before accessing clinical resources",
        )
    return user


def require_role(role: str):
    """FastAPI dependency factory enforcing that the authenticated user has the required role."""

    async def _role_checker(user: dict = Depends(get_current_user)) -> dict:
        if user.get("role") != role:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{role}' required",
            )
        return user

    return _role_checker


async def bootstrap_admin_user() -> None:
    """
    Create the default admin user on first startup if it does not exist.
    Marks must_change_password=True so the bootstrapped password must be changed
    on first login.
    """
    settings = get_settings()
    existing = await get_user_by_username(settings.ADMIN_USERNAME)
    if existing:
        logger.info("Admin user '%s' already exists", settings.ADMIN_USERNAME)
        return

    logger.info("Creating default admin user: %s", settings.ADMIN_USERNAME)
    await create_user(
        username=settings.ADMIN_USERNAME,
        password_hash=hash_password(settings.ADMIN_PASSWORD),
        full_name="Administrator",
        role="admin",
        org_id=DEFAULT_ORG_ID,
        must_change_password=True,
    )
    logger.info("Default admin user created successfully")
