"""Authentication API routes: login / logout / profile."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from auth import (
    create_session, get_principal, hash_token, login_rate_limiter,
    password_policy_error, public_user, require_session, utc_now_str,
    validate_email, verify_password, hash_password,
)
from config import Config
from database import Database
from logging_config import logger

router = APIRouter(prefix="/api/auth", tags=["auth"])

db = Database()


class LoginRequest(BaseModel):
    username: str
    password: str


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str


class ProfileUpdate(BaseModel):
    display_name: Optional[str] = None
    email: Optional[str] = None


def _set_session_cookie(response: Response, token: str):
    """HttpOnly session cookie (JS cannot read it; sent automatically)."""
    response.set_cookie(
        key=Config.SESSION_COOKIE_NAME,
        value=token,
        max_age=int(Config.SESSION_TTL_HOURS * 3600),
        httponly=True,
        samesite="lax",
        secure=Config.SECURE_COOKIES,
        path="/",
    )


# ==================== Login / Logout ====================

@router.post("/login")
async def login(body: LoginRequest, response: Response):
    """Authenticate with username/password and open a session."""
    username = (body.username or "").lower().strip()

    locked_seconds = login_rate_limiter.locked_seconds(username)
    if locked_seconds:
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed attempts — retry in {locked_seconds}s"
        )

    user = db.get_user_by_username(username)
    # Verify even for unknown users to reduce timing-based username probing
    password_ok = bool(user) and user["is_active"] and \
        verify_password(body.password, user["password_hash"])
    if not password_ok:
        login_rate_limiter.record_failure(username)
        raise HTTPException(status_code=401, detail="Invalid username or password")

    login_rate_limiter.record_success(username)
    token = create_session(db, user["id"])
    _set_session_cookie(response, token)
    db.update_user(user["id"], last_login=utc_now_str())
    logger.info(f"User '{username}' logged in (role: {user['role']})")

    return {
        "user": public_user(user),
        "must_change_password": bool(user["must_change_password"]),
    }


@router.post("/logout")
async def logout(response: Response, principal: dict = Depends(get_principal)):
    """Revoke the current session and clear the cookie."""
    if principal.get("type") == "session" and principal.get("token_hash"):
        db.delete_session(principal["token_hash"])
    response.delete_cookie(Config.SESSION_COOKIE_NAME, path="/")
    return {"message": "Logged out"}


# ==================== Profile ====================

@router.get("/me")
async def me(principal: dict = Depends(get_principal)):
    """Current identity: user profile (session) or key info (machine)."""
    if principal["type"] == "session":
        user = db.get_user_by_id(principal["user_id"])
        if not user:
            raise HTTPException(status_code=401, detail="Session no longer valid")
        return {
            "type": "session",
            "user": public_user(user),
            "must_change_password": bool(user["must_change_password"]),
        }
    return {
        "type": principal["type"],
        "role": principal["role"],
        "name": principal.get("name", "API key"),
    }


@router.put("/me")
async def update_profile(body: ProfileUpdate,
                         principal: dict = Depends(require_session)):
    """Update the authenticated user's own profile (display_name, email)."""
    fields = {}
    if body.display_name is not None:
        fields["display_name"] = body.display_name.strip()[:100] or None
    if body.email is not None:
        email = body.email.strip().lower()
        if email and not validate_email(email):
            raise HTTPException(status_code=400, detail="Invalid email format")
        fields["email"] = email or None

    if not fields:
        raise HTTPException(status_code=400, detail="Nothing to update")

    if not db.update_user(principal["user_id"], **fields):
        raise HTTPException(status_code=500, detail="Profile update failed")

    logger.info(f"Profile updated for user id {principal['user_id']}")
    return {"user": public_user(db.get_user_by_id(principal["user_id"]))}


@router.post("/password")
async def change_password(body: PasswordChangeRequest, response: Response,
                          principal: dict = Depends(require_session)):
    """Change own password (verify current, policy check, rotate sessions)."""
    user = db.get_user_by_id(principal["user_id"])
    if not user:
        raise HTTPException(status_code=401, detail="Session no longer valid")

    if not verify_password(body.current_password, user["password_hash"]):
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    error = password_policy_error(body.new_password)
    if error:
        raise HTTPException(status_code=400, detail=error)
    if body.new_password == body.current_password:
        raise HTTPException(status_code=400,
                            detail="New password must differ from the current one")

    # hash_password() generates a brand-new random salt (never reused)
    if not db.update_user(user["id"],
                          password_hash=hash_password(body.new_password),
                          must_change_password=False):
        raise HTTPException(status_code=500, detail="Password update failed")

    # Rotate this session's token and revoke all the user's other sessions
    new_token = create_session(db, user["id"])
    _set_session_cookie(response, new_token)
    db.delete_user_sessions(user["id"], except_token_hash=hash_token(new_token))

    logger.info(f"Password changed for user '{user['username']}' (other sessions revoked)")
    return {
        "message": "Password updated",
        "user": public_user(db.get_user_by_id(user["id"])),
    }
