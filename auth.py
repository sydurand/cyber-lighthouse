"""Authentication core: password hashing, sessions, API keys, bootstrap.

Design notes:
  - Passwords: PBKDF2-HMAC-SHA256, 600 000 iterations, with a MANDATORY fresh
    random 16-byte salt per password. Stored as:
        pbkdf2_sha256$<iterations>$<salt_hex>$<hash_hex>
    hash_password() always generates its own salt (no salt parameter exists),
    so no code path can produce an unsalted hash. A new salt is generated on
    every password change/reset.
  - Sessions: high-entropy random token -> only its SHA-256 hash is stored in
    DB; the raw token lives exclusively in an HttpOnly cookie. (Salting is not
    needed to hash high-entropy random secrets — it protects low-entropy
    passwords.)
  - API keys: 'clh_<random>' shown once at creation; only the hash is stored.
  - FastAPI dependencies (get_principal / require_admin / require_session)
    gate routes by resolved principal.
"""
import hashlib
import hmac
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request

from config import Config
from logging_config import logger

# ---------------------------------------------------------------------------
# Password hashing (PBKDF2 with mandatory per-password random salt)
# ---------------------------------------------------------------------------

PBKDF2_ITERATIONS = 600_000
SALT_BYTES = 16
MIN_PASSWORD_LENGTH = 8
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,31}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def hash_password(password: str) -> str:
    """Hash a password with a fresh, mandatory random salt.

    The salt is always generated internally (secrets.token_bytes) — callers
    cannot supply or omit it, so every stored hash is salted and unique, even
    for two users sharing the same password.
    """
    if not password:
        raise ValueError("Cannot hash an empty password")
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against its stored salted hash (constant-time)."""
    try:
        algo, iters, salt_hex, hash_hex = (stored_hash or "").split("$")
        if algo != "pbkdf2_sha256":
            logger.warning(f"Unknown password hash algorithm in DB: {algo!r}")
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iters)
        )
        return hmac.compare_digest(digest.hex(), hash_hex)
    except (ValueError, TypeError):
        return False


def generate_password(char_count: int = 16) -> str:
    """Random URL-safe password (for admin bootstrap / generated resets)."""
    return secrets.token_urlsafe(char_count)


# ---------------------------------------------------------------------------
# Input validation helpers
# ---------------------------------------------------------------------------

def password_policy_error(password: str):
    """Return an error message if the password violates policy, else None."""
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
    return None


def username_error(username: str):
    """Return an error message if the username is invalid, else None."""
    if not username or not USERNAME_RE.match(username):
        return ("Username must be 3-32 characters: lowercase letters, digits, "
                "'.', '_' or '-', starting with a letter/digit")
    return None


def validate_email(email: str) -> bool:
    """Empty/None emails are allowed (field is optional); format checked if set."""
    return not email or bool(EMAIL_RE.match(email.strip()))


def utc_now_str() -> str:
    """UTC timestamp string matching SQLite datetime('now') format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def public_user(user: dict) -> dict:
    """User dict safe for API responses (never password_hash)."""
    if not user:
        return None
    return {
        "id": user.get("id"),
        "username": user.get("username"),
        "email": user.get("email"),
        "display_name": user.get("display_name"),
        "role": user.get("role"),
        "is_active": bool(user.get("is_active", 1)),
        "must_change_password": bool(user.get("must_change_password", 0)),
        "created_at": user.get("created_at"),
        "last_login": user.get("last_login"),
    }


# ---------------------------------------------------------------------------
# Tokens: sessions & API keys
# ---------------------------------------------------------------------------

def hash_token(token: str) -> str:
    """SHA-256 of a high-entropy random secret (token / API key)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def generate_api_key() -> tuple:
    """Return (full_key, key_hash, display_prefix). Only hash+prefix are stored."""
    full_key = f"clh_{secrets.token_urlsafe(32)}"
    return full_key, hash_token(full_key), full_key[:12] + "…"


def create_session(db, user_id: int) -> str:
    """Create a DB session for a user; returns the raw token (for the cookie)."""
    token = generate_session_token()
    expires_at = (datetime.now(timezone.utc)
                  + timedelta(hours=Config.SESSION_TTL_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
    db.create_session(hash_token(token), user_id, expires_at)
    return token


def get_session_user(db, token: str):
    """Resolve a raw session token to its active user, or None."""
    if not token:
        return None
    return db.get_session_user(hash_token(token))


# Throttle last_used_at writes to keep SQLite traffic low on chatty clients
_key_last_touch = {}
_key_touch_lock = threading.Lock()
TOUCH_THROTTLE_SECONDS = 60


def touch_api_key_throttled(db, key_id: int):
    now = time.monotonic()
    with _key_touch_lock:
        if now - _key_last_touch.get(key_id, 0) < TOUCH_THROTTLE_SECONDS:
            return
        _key_last_touch[key_id] = now
    db.touch_api_key(key_id)


# ---------------------------------------------------------------------------
# Login brute-force protection (in-memory, per username)
# ---------------------------------------------------------------------------

class LoginRateLimiter:
    """Lock a username for an exponentially growing window after repeated
    failed login attempts. Thread-safe; not shared across processes (single
    uvicorn process deployment, acceptable)."""

    def __init__(self, max_attempts: int = 5, base_lockout_seconds: int = 60,
                 max_lockout_seconds: int = 900):
        self.max_attempts = max_attempts
        self.base_lockout_seconds = base_lockout_seconds
        self.max_lockout_seconds = max_lockout_seconds
        self._failures = {}  # username -> {"count": int, "locked_until": float}
        self._lock = threading.Lock()

    def locked_seconds(self, username: str) -> int:
        """Remaining lockout in seconds (0 when not locked)."""
        with self._lock:
            entry = self._failures.get(username)
            if not entry:
                return 0
            remaining = entry["locked_until"] - time.monotonic()
            if remaining <= 0:
                # Lock expired: keep failure count so the next wave locks faster
                entry["locked_until"] = 0.0
                return 0
            return int(remaining) + 1

    def record_failure(self, username: str):
        with self._lock:
            entry = self._failures.setdefault(username, {"count": 0, "locked_until": 0.0})
            entry["count"] += 1
            if entry["count"] >= self.max_attempts:
                over = entry["count"] - self.max_attempts
                lockout = min(self.base_lockout_seconds * (2 ** over),
                              self.max_lockout_seconds)
                entry["locked_until"] = time.monotonic() + lockout
                logger.warning(
                    f"Login locked for '{username}' during {lockout}s "
                    f"({entry['count']} consecutive failures)"
                )

    def record_success(self, username: str):
        with self._lock:
            self._failures.pop(username, None)


login_rate_limiter = LoginRateLimiter()


# ---------------------------------------------------------------------------
# Admin bootstrap
# ---------------------------------------------------------------------------

def ensure_admin_user(db):
    """Create the initial admin account when no admin exists.

    Returns (username, generated_password) when a new admin was created,
    else None. The generated password is printed once to stdout (and logged)
    so the operator can log in; a change is forced at first login.
    """
    if db.has_role("admin"):
        return None

    username = Config.BOOTSTRAP_ADMIN_USERNAME or "admin"
    password = generate_password(16)
    user_id = db.create_user(
        username, hash_password(password), role="admin",
        display_name="Administrator", must_change_password=True
    )
    if user_id is None:
        logger.warning(
            f"Admin bootstrap skipped: username '{username}' already exists "
            "without the admin role. Promote it manually or change "
            "BOOTSTRAP_ADMIN_USERNAME."
        )
        return None

    banner = (
        "\n" + "=" * 64 + "\n"
        "  Cyber-Lighthouse — INITIAL ADMIN ACCOUNT\n"
        f"  Username : {username}\n"
        f"  Password : {password}\n"
        "  (change is forced at first login)\n" +
        "=" * 64
    )
    print(banner, flush=True)
    logger.warning("Initial admin account created: username='%s' — change the "
                   "generated password at first login", username)
    logger.warning("Temporary admin password (printed once): %s", password)
    return username, password


# ---------------------------------------------------------------------------
# FastAPI dependencies
# ---------------------------------------------------------------------------

def get_principal(request: Request) -> dict:
    """The authenticated principal resolved by the server middleware."""
    principal = getattr(request.state, "principal", None)
    if not principal:
        raise HTTPException(status_code=401, detail="Authentication required")
    return principal


def require_admin(request: Request) -> dict:
    """Reject non-admin principals (users with 'user' role, etc.)."""
    principal = get_principal(request)
    if principal.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return principal


def require_session(request: Request) -> dict:
    """For profile endpoints: API keys have no user profile."""
    principal = get_principal(request)
    if principal.get("type") != "session":
        raise HTTPException(status_code=403,
                            detail="A user session is required for profile operations")
    return principal
