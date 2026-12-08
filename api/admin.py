"""Admin API: user management and API keys (admin role required)."""
import os
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import (
    generate_password, get_principal, hash_password, password_policy_error,
    public_user, require_admin, utc_now_str, validate_email, username_error,
    generate_api_key,
)
from database import Database
from logging_config import logger

router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
    # Every route in this module requires the admin role
    dependencies=[Depends(require_admin)],
)

db = Database()


# ============================================================================
# Users
# ============================================================================

class UserCreate(BaseModel):
    username: str
    password: Optional[str] = None      # omitted/empty -> generated, shown once
    role: str = "user"
    email: Optional[str] = None
    display_name: Optional[str] = None


class UserUpdate(BaseModel):
    role: Optional[str] = None
    is_active: Optional[bool] = None
    email: Optional[str] = None
    display_name: Optional[str] = None


@router.get("/users")
async def list_users():
    """List all users (without password material)."""
    users = [public_user(u) for u in db.list_users()]
    return {"users": users, "count": len(users)}


@router.post("/users")
async def create_user(body: UserCreate):
    """Create a user. Without a provided password, one is generated and
    returned ONCE (with a forced change at first login)."""
    username = (body.username or "").lower().strip()
    error = username_error(username)
    if error:
        raise HTTPException(status_code=400, detail=error)
    if body.role not in ("user", "admin"):
        raise HTTPException(status_code=400, detail="Role must be 'user' or 'admin'")
    if body.email and not validate_email(body.email):
        raise HTTPException(status_code=400, detail="Invalid email format")

    generated = None
    password = body.password
    if not password:
        password = generated = generate_password(16)
    else:
        error = password_policy_error(password)
        if error:
            raise HTTPException(status_code=400, detail=error)

    user_id = db.create_user(
        username, hash_password(password), role=body.role,
        email=(body.email or "").strip().lower() or None,
        display_name=(body.display_name or "").strip() or None,
        must_change_password=bool(generated),
    )
    if user_id is None:
        raise HTTPException(status_code=409, detail="Username already exists")

    logger.info(f"Admin created user '{username}' (role: {body.role})")
    result = {"message": f"User '{username}' created",
              "user": public_user(db.get_user_by_id(user_id))}
    if generated:
        result["password"] = generated
        result["warning"] = ("Generated password shown once — the user must "
                             "change it at first login.")
    return result


@router.put("/users/{user_id}")
async def update_user(user_id: int, body: UserUpdate,
                     principal: dict = Depends(get_principal)):
    """Update a user: role, activation, email, display_name."""
    target = db.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    fields = {}

    if body.role is not None:
        if body.role not in ("user", "admin"):
            raise HTTPException(status_code=400, detail="Role must be 'user' or 'admin'")
        fields["role"] = body.role

    if body.is_active is not None:
        fields["is_active"] = body.is_active

    # Guard: never demote/deactivate the last active admin, never let an
    # admin deactivate their own account.
    loses_admin = target["role"] == "admin" and target["is_active"] and (
        fields.get("role") == "user" or fields.get("is_active") is False
    )
    if loses_admin and db.count_active_admins() <= 1:
        raise HTTPException(status_code=400,
                            detail="Cannot demote or deactivate the last active admin")
    if body.is_active is False and principal.get("type") == "session" \
            and principal.get("user_id") == user_id:
        raise HTTPException(status_code=400, detail="You cannot deactivate your own account")

    if body.email is not None:
        email = body.email.strip().lower()
        if email and not validate_email(email):
            raise HTTPException(status_code=400, detail="Invalid email format")
        fields["email"] = email or None
    if body.display_name is not None:
        fields["display_name"] = body.display_name.strip()[:100] or None

    if not fields:
        raise HTTPException(status_code=400, detail="Nothing to update")

    if not db.update_user(user_id, **fields):
        raise HTTPException(status_code=500, detail="User update failed")

    # Deactivation must not leave live sessions behind
    if fields.get("is_active") is False:
        db.delete_user_sessions(user_id)

    logger.info(f"Admin updated user '{target['username']}': {list(fields)}")
    return {"message": "User updated", "user": public_user(db.get_user_by_id(user_id))}


@router.post("/users/{user_id}/reset-password")
async def reset_user_password(user_id: int):
    """Generate a new random password (shown once); forces change at next login
    and revokes the user's sessions."""
    target = db.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    new_password = generate_password(16)
    if not db.update_user(user_id, password_hash=hash_password(new_password),
                          must_change_password=True):
        raise HTTPException(status_code=500, detail="Password reset failed")
    db.delete_user_sessions(user_id)

    logger.info(f"Admin reset password for user '{target['username']}'")
    return {
        "message": f"Password reset for '{target['username']}'",
        "password": new_password,
        "warning": "Shown once — the user must change it at first login.",
    }


@router.delete("/users/{user_id}")
async def delete_user(user_id: int, principal: dict = Depends(get_principal)):
    """Delete a user (and revoke their sessions)."""
    target = db.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if principal.get("type") == "session" and principal.get("user_id") == user_id:
        raise HTTPException(status_code=400, detail="You cannot delete your own account")
    if target["role"] == "admin" and target["is_active"] and db.count_active_admins() <= 1:
        raise HTTPException(status_code=400, detail="Cannot delete the last active admin")

    db.delete_user(user_id)
    logger.info(f"Admin deleted user '{target['username']}'")
    return {"message": f"User '{target['username']}' deleted"}


# ============================================================================
# API Keys
# ============================================================================

class ApiKeyCreate(BaseModel):
    name: str
    role: str = "user"                  # key permissions: 'user' or 'admin'
    expires_in_days: Optional[int] = None


class ApiKeyUpdate(BaseModel):
    name: Optional[str] = None
    is_active: Optional[bool] = None


@router.get("/api-keys")
async def list_api_keys():
    """List API keys — prefix only, never the hash/secret."""
    keys = db.list_api_keys()
    for key in keys:
        key["is_active"] = bool(key["is_active"])
        key["expired"] = bool(key["expires_at"] and key["expires_at"] <= utc_now_str())
    return {
        "api_keys": keys,
        "count": len(keys),
        # The legacy env API_KEY stays active but is not manageable here
        "env_key_enabled": bool(os.getenv("API_KEY", "")),
    }


@router.post("/api-keys")
async def create_api_key(body: ApiKeyCreate,
                         principal: dict = Depends(get_principal)):
    """Create an API key. The secret is returned ONCE and only its hash is stored."""
    name = (body.name or "").strip()
    if not name or len(name) > 64:
        raise HTTPException(status_code=400, detail="Name is required (max 64 chars)")
    if body.role not in ("user", "admin"):
        raise HTTPException(status_code=400, detail="Role must be 'user' or 'admin'")
    if body.expires_in_days is not None and not (0 < body.expires_in_days <= 3650):
        raise HTTPException(status_code=400,
                            detail="expires_in_days must be between 1 and 3650")

    expires_at = None
    if body.expires_in_days:
        expires_at = (datetime.now(timezone.utc)
                      + timedelta(days=body.expires_in_days)).strftime("%Y-%m-%d %H:%M:%S")

    full_key, key_hash, key_prefix = generate_api_key()
    key_id = db.create_api_key(
        name, key_hash, key_prefix, role=body.role,
        created_by=principal.get("user_id"),  # None when created via the env key
        expires_at=expires_at,
    )
    if key_id is None:
        raise HTTPException(status_code=500, detail="API key creation failed")

    logger.info(f"API key '{name}' created (role: {body.role})")
    return {
        "message": f"API key '{name}' created",
        "key": full_key,
        "api_key": {"id": key_id, "name": name, "key_prefix": key_prefix,
                    "role": body.role, "expires_at": expires_at, "is_active": True},
        "warning": "Store this key now: it is shown once and cannot be retrieved later.",
    }


@router.put("/api-keys/{key_id}")
async def update_api_key(key_id: int, body: ApiKeyUpdate):
    """Rename and/or (de)activate an API key. Deactivation is immediate."""
    keys = {k["id"]: k for k in db.list_api_keys()}
    if key_id not in keys:
        raise HTTPException(status_code=404, detail="API key not found")
    if body.name is None and body.is_active is None:
        raise HTTPException(status_code=400, detail="Nothing to update")
    if body.name is not None and (not body.name.strip() or len(body.name.strip()) > 64):
        raise HTTPException(status_code=400, detail="Name required (max 64 chars)")

    db.update_api_key(key_id,
                      name=body.name.strip() if body.name is not None else None,
                      is_active=body.is_active)
    logger.info(f"API key {key_id} updated (active: {body.is_active})")
    return {"message": "API key updated"}


@router.delete("/api-keys/{key_id}")
async def delete_api_key(key_id: int):
    """Revoke (delete) an API key — immediate effect."""
    if not db.delete_api_key(key_id):
        raise HTTPException(status_code=404, detail="API key not found")
    logger.info(f"API key {key_id} revoked (deleted)")
    return {"message": "API key revoked"}
