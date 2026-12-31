"""
Project Cura - Authentication API Routes.

Provides login, invitation-gated signup, refresh token rotation, logout,
first-login password change, lockout protection, and auth audit logging.
"""

import contextlib
import hmac
import logging
import time
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, field_validator

from app.config import DEFAULT_ORG_ID, get_settings
from app.middleware.auth import (
    create_access_token,
    generate_refresh_token,
    get_current_user_allow_password_change,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.middleware.rate_limiter import enforce_rate_limit, get_client_ip
from app.models.database import (
    create_refresh_token,
    create_user,
    get_refresh_token,
    get_user_by_id,
    get_user_by_username,
    log_audit,
    revoke_all_user_refresh_tokens,
    revoke_refresh_token,
    update_user_last_login,
    update_user_password,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])

MAX_FAILED_LOGIN_ATTEMPTS = 5
LOCKOUT_DURATION_SECONDS = 15 * 60  # 15 minutes
_failed_logins: dict[str, dict[str, float | int]] = {}


def _validate_bcrypt_length(password: str) -> str:
    """Reject passwords longer than 72 UTF-8 bytes so bcrypt never silently truncates."""
    if not password:
        raise ValueError("Password cannot be empty")
    if len(password.encode("utf-8")) > 72:
        raise ValueError("Password must be at most 72 bytes")
    return password


_client_ip = get_client_ip


def _user_agent(request: Request) -> str:
    return request.headers.get("user-agent", "")[:512]


class LoginRequest(BaseModel):
    """Login request body."""

    username: str
    password: str

    @field_validator("password")
    @classmethod
    def check_password_len(cls, v: str) -> str:
        return _validate_bcrypt_length(v)


class SignupRequest(BaseModel):
    """Signup request body for new doctors."""

    username: str
    password: str
    full_name: str
    expertise: str
    credentials: str
    invite_code: str = ""

    @field_validator("password")
    @classmethod
    def check_password_len(cls, v: str) -> str:
        return _validate_bcrypt_length(v)


class RefreshRequest(BaseModel):
    """Refresh token rotation request."""

    refresh_token: str


class LogoutRequest(BaseModel):
    """Logout request revoking the presented refresh token."""

    refresh_token: str = ""


class ChangePasswordRequest(BaseModel):
    """Password change request for authenticated users."""

    current_password: str
    new_password: str

    @field_validator("current_password", "new_password")
    @classmethod
    def check_password_len(cls, v: str) -> str:
        return _validate_bcrypt_length(v)


class LoginResponse(BaseModel):
    """Login/signup/refresh response with short-lived JWT access token and refresh token."""

    access_token: str
    refresh_token: str = ""
    token_type: str = "bearer"
    username: str
    full_name: str
    role: str
    org_id: str = DEFAULT_ORG_ID
    must_change_password: bool = False
    expertise: str = ""
    credentials: str = ""


class UserInfoResponse(BaseModel):
    """Current user information."""

    username: str
    full_name: str
    role: str
    org_id: str = DEFAULT_ORG_ID
    must_change_password: bool = False
    expertise: str = ""
    credentials: str = ""


async def _issue_token_pair(
    user: dict,
    user_agent: str,
) -> tuple[str, str]:
    """Create a 60-minute JWT access token and persist a hashed refresh token."""
    settings = get_settings()
    org_id = str(user.get("org_id") or DEFAULT_ORG_ID)
    must_change = bool(user.get("must_change_password", False))
    access_token = create_access_token(
        {
            "sub": user["username"],
            "role": user.get("role", "doctor"),
            "org_id": org_id,
            "must_change_password": must_change,
        }
    )

    raw_refresh, token_hash = generate_refresh_token()
    expires_at = (
        datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    ).isoformat()
    user_id = user.get("id")
    if user_id is not None:
        await create_refresh_token(
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
            user_agent=user_agent,
        )
    return access_token, raw_refresh


@router.post("/signup", response_model=LoginResponse)
async def signup(request: SignupRequest, http_request: Request) -> LoginResponse:
    """
    Register a new doctor and return access + refresh tokens.
    Requires a matching invite_code in production (or whenever SIGNUP_INVITE_CODE is set).
    """
    settings = get_settings()
    expected_invite = (settings.SIGNUP_INVITE_CODE or "").strip()
    is_prod = settings.APP_ENV.strip().lower() == "production"

    if (is_prod or expected_invite) and (
        not expected_invite or not hmac.compare_digest(request.invite_code.strip(), expected_invite)
    ):
        with contextlib.suppress(Exception):
            await log_audit(
                username=request.username,
                action="signup_denied",
                resource_type="auth",
                ip_address=_client_ip(http_request),
                details={"user_agent": _user_agent(http_request)},
            )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Valid invitation code is required to sign up",
        )

    existing = await get_user_by_username(request.username)
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username already taken",
        )

    hashed = hash_password(request.password)
    user = await create_user(
        username=request.username,
        password_hash=hashed,
        full_name=request.full_name,
        role="doctor",
        expertise=request.expertise,
        credentials=request.credentials,
        org_id=DEFAULT_ORG_ID,
        must_change_password=False,
    )

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not create user account",
        )

    ip_addr = _client_ip(http_request)
    ua = _user_agent(http_request)
    access_token, refresh_token = await _issue_token_pair(user, user_agent=ua)

    with contextlib.suppress(Exception):
        await update_user_last_login(request.username)

    with contextlib.suppress(Exception):
        await log_audit(
            username=request.username,
            action="signup",
            resource_type="auth",
            ip_address=ip_addr,
            details={"role": "doctor", "expertise": request.expertise, "user_agent": ua},
        )

    logger.info("New doctor '%s' registered successfully", request.username)

    return LoginResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        username=user["username"],
        full_name=user.get("full_name", ""),
        role=user.get("role", "doctor"),
        org_id=str(user.get("org_id") or DEFAULT_ORG_ID),
        must_change_password=False,
        expertise=user.get("expertise", ""),
        credentials=user.get("credentials", ""),
    )


@router.post("/login", response_model=LoginResponse)
async def login(request: LoginRequest, http_request: Request) -> LoginResponse:
    """
    Authenticate a user and return short-lived access + refresh tokens.
    Locks out a username for 15 minutes after 5 consecutive failed logins.
    """
    ip_addr = _client_ip(http_request)
    ua = _user_agent(http_request)
    uname_key = request.username.strip().lower()
    now = time.monotonic()

    state = _failed_logins.get(uname_key)
    if state:
        locked_until = float(state.get("locked_until", 0.0))
        if locked_until > now:
            retry_after = max(1, int(locked_until - now))
            with contextlib.suppress(Exception):
                await log_audit(
                    username=request.username,
                    action="login_locked",
                    resource_type="auth",
                    ip_address=ip_addr,
                    details={"user_agent": ua},
                )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed login attempts. Try again in 15 minutes.",
                headers={"Retry-After": str(retry_after)},
            )
        if locked_until and locked_until <= now:
            _failed_logins.pop(uname_key, None)

    settings = get_settings()
    await enforce_rate_limit(
        scope="login_user",
        identity=uname_key or "unknown",
        limit=settings.RATE_LIMIT_LOGIN_USER_PER_MIN,
        window_seconds=60,
        detail="Too many login attempts for this username. Please wait a minute.",
    )

    user = await get_user_by_username(request.username)
    if user is None or not verify_password(request.password, user.get("password_hash", "")):
        prev = _failed_logins.get(uname_key, {"count": 0, "locked_until": 0.0})
        new_count = int(prev["count"]) + 1
        locked_until = (
            now + LOCKOUT_DURATION_SECONDS if new_count >= MAX_FAILED_LOGIN_ATTEMPTS else 0.0
        )
        _failed_logins[uname_key] = {"count": new_count, "locked_until": locked_until}
        logger.warning("Failed login attempt for user: %s", request.username)
        with contextlib.suppress(Exception):
            await log_audit(
                username=request.username,
                action="failed_login",
                resource_type="auth",
                ip_address=ip_addr,
                details={"user_agent": ua, "attempt": new_count},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    _failed_logins.pop(uname_key, None)
    access_token, refresh_token = await _issue_token_pair(user, user_agent=ua)

    with contextlib.suppress(Exception):
        await update_user_last_login(request.username)

    with contextlib.suppress(Exception):
        await log_audit(
            username=request.username,
            action="login",
            resource_type="auth",
            ip_address=ip_addr,
            details={"role": user.get("role", "doctor"), "user_agent": ua},
        )

    logger.info("User '%s' logged in successfully", request.username)

    return LoginResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        username=user["username"],
        full_name=user.get("full_name", ""),
        role=user.get("role", "doctor"),
        org_id=str(user.get("org_id") or DEFAULT_ORG_ID),
        must_change_password=bool(user.get("must_change_password", False)),
        expertise=user.get("expertise", ""),
        credentials=user.get("credentials", ""),
    )


@router.post("/refresh", response_model=LoginResponse)
async def refresh_session(request: RefreshRequest, http_request: Request) -> LoginResponse:
    """
    Rotate a refresh token and return a new access + refresh token pair.
    Rejects expired, unknown, or already-revoked tokens.
    """
    if not request.refresh_token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token required",
        )

    token_hash = hash_refresh_token(request.refresh_token)
    record = await get_refresh_token(token_hash)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        )

    if record.get("revoked_at"):
        # Token reuse detected: revoke all active sessions for this user
        await revoke_all_user_refresh_tokens(record["user_id"])
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked",
        )

    expires_raw = str(record.get("expires_at", ""))
    try:
        expires_at = datetime.fromisoformat(expires_raw.replace("Z", "+00:00"))
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
    except ValueError as err:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token expiry",
        ) from err

    if expires_at <= datetime.now(UTC):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token expired",
        )

    user = await get_user_by_id(record["user_id"])
    if user is None or not user.get("is_active", True):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
        )

    await revoke_refresh_token(token_hash)

    ip_addr = _client_ip(http_request)
    ua = _user_agent(http_request)
    access_token, new_refresh = await _issue_token_pair(user, user_agent=ua)

    with contextlib.suppress(Exception):
        await log_audit(
            username=user["username"],
            action="token_refresh",
            resource_type="auth",
            ip_address=ip_addr,
            details={"user_agent": ua},
        )

    return LoginResponse(
        access_token=access_token,
        refresh_token=new_refresh,
        username=user["username"],
        full_name=user.get("full_name", ""),
        role=user.get("role", "doctor"),
        org_id=str(user.get("org_id") or DEFAULT_ORG_ID),
        must_change_password=bool(user.get("must_change_password", False)),
        expertise=user.get("expertise", ""),
        credentials=user.get("credentials", ""),
    )


@router.post("/logout")
async def logout(request: LogoutRequest, http_request: Request) -> dict:
    """Revoke the presented refresh token and record a logout audit event."""
    ip_addr = _client_ip(http_request)
    ua = _user_agent(http_request)
    username = "anonymous"

    if request.refresh_token.strip():
        token_hash = hash_refresh_token(request.refresh_token)
        record = await get_refresh_token(token_hash)
        if record is not None:
            user = await get_user_by_id(record["user_id"])
            if user:
                username = user["username"]
            await revoke_refresh_token(token_hash)

    with contextlib.suppress(Exception):
        await log_audit(
            username=username,
            action="logout",
            resource_type="auth",
            ip_address=ip_addr,
            details={"user_agent": ua},
        )

    return {"status": "logged_out"}


@router.post("/change-password", response_model=LoginResponse)
async def change_password(
    request: ChangePasswordRequest,
    http_request: Request,
    user: dict = Depends(get_current_user_allow_password_change),
) -> LoginResponse:
    """Change the authenticated user's password and clear must_change_password."""
    if not verify_password(request.current_password, user.get("password_hash", "")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect",
        )

    new_hash = hash_password(request.new_password)
    updated = await update_user_password(
        user["username"],
        password_hash=new_hash,
        must_change_password=False,
    )
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update password",
        )

    if user.get("id") is not None:
        await revoke_all_user_refresh_tokens(user["id"])

    ip_addr = _client_ip(http_request)
    ua = _user_agent(http_request)
    updated_user = {**user, "must_change_password": False}
    access_token, refresh_token = await _issue_token_pair(updated_user, user_agent=ua)

    with contextlib.suppress(Exception):
        await log_audit(
            username=user["username"],
            action="password_change",
            resource_type="auth",
            ip_address=ip_addr,
            details={"user_agent": ua},
        )

    return LoginResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        username=user["username"],
        full_name=user.get("full_name", ""),
        role=user.get("role", "doctor"),
        org_id=str(user.get("org_id") or DEFAULT_ORG_ID),
        must_change_password=False,
        expertise=user.get("expertise", ""),
        credentials=user.get("credentials", ""),
    )


@router.get("/me", response_model=UserInfoResponse)
async def get_me(
    user: dict = Depends(get_current_user_allow_password_change),
) -> UserInfoResponse:
    """Get the current authenticated user's information."""
    return UserInfoResponse(
        username=user.get("username", ""),
        full_name=user.get("full_name", ""),
        role=user.get("role", ""),
        org_id=str(user.get("org_id") or DEFAULT_ORG_ID),
        must_change_password=bool(user.get("must_change_password", False)),
        expertise=user.get("expertise", ""),
        credentials=user.get("credentials", ""),
    )
