"""FastAPI web server for Cyber-Lighthouse dashboard."""
import hmac
import os
import time
from datetime import datetime
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import Depends, FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import re

from api import router, set_server_start_time
from auth import (
    ensure_admin_user, get_session_user, hash_token,
    require_admin, touch_api_key_throttled,
)
from config import Config
from database import Database
from logging_config import logger
from task_scheduler import get_scheduler


def get_version() -> str:
    """Read version from pyproject.toml."""
    pyproject_path = Path(__file__).parent / "pyproject.toml"
    if pyproject_path.exists():
        with open(pyproject_path, "r") as f:
            content = f.read()
            match = re.search(r'version\s*=\s*"(\d+\.\d+\.\d+)"', content)
            if match:
                return match.group(1)
    return "0.12.0"


# ============================================================================
# Authentication (user sessions + API keys)
# ============================================================================

# Legacy single machine key (kept as admin-level bypass for automation)
API_KEY = os.getenv("API_KEY", "")

# Paths that never require authentication (static assets, the dashboard shell,
# docs, the health probe and the login endpoint).
_PUBLIC_PREFIXES = ("/static",)
_PUBLIC_PATHS = ("/", "/health", "/docs", "/openapi.json", "/redoc")
_LOGIN_PATH = "/api/auth/login"
# Endpoints still reachable while a forced password change is pending
_MUST_CHANGE_ALLOWED = {"/api/auth/me", "/api/auth/password", "/api/auth/logout"}
_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")

_auth_db = Database()


async def auth_middleware(request: Request, call_next):
    """Protect /api/* with a user session cookie or a valid X-API-Key.

    Resolves a principal (session user, admin DB key, user DB key or the
    legacy env API_KEY) and stores it on request.state. Also enforces:
      - forced password change (session users),
      - CSRF check on cookie-session mutations (X-Requested-With header).
    """
    path = request.url.path
    if (path in _PUBLIC_PATHS or path in (_LOGIN_PATH,)
            or path.startswith(_PUBLIC_PREFIXES)
            or not path.startswith("/api")):
        return await call_next(request)

    principal = None

    # 1) Machine access: X-API-Key header (legacy env key, then admin-managed keys)
    provided_key = request.headers.get("X-API-Key", "")
    if provided_key:
        if API_KEY and hmac.compare_digest(provided_key, API_KEY):
            # Constant-time comparison to avoid leaking the key via timing
            principal = {"type": "env_key", "role": "admin", "name": "env API_KEY"}
        else:
            record = _auth_db.get_active_api_key(hash_token(provided_key))
            if record:
                principal = {"type": "api_key", "role": record["role"],
                             "key_id": record["id"], "name": record["name"]}
                touch_api_key_throttled(_auth_db, record["id"])

    # 2) User session cookie (HttpOnly)
    if principal is None:
        token = request.cookies.get(Config.SESSION_COOKIE_NAME)
        user = get_session_user(_auth_db, token) if token else None
        if user:
            principal = {
                "type": "session",
                "user_id": user["id"],
                "username": user["username"],
                "role": user["role"],
                "must_change_password": bool(user["must_change_password"]),
                "token_hash": user["session_token_hash"],
            }

    if principal is None:
        return JSONResponse(
            status_code=401,
            content={"error": "Authentication required",
                     "detail": "Sign in via the dashboard, or send a valid X-API-Key header."}
        )

    request.state.principal = principal

    # Forced password change: only profile-security endpoints are reachable
    if (principal["type"] == "session" and principal["must_change_password"]
            and path not in _MUST_CHANGE_ALLOWED):
        return JSONResponse(
            status_code=403,
            content={"error": "Password change required",
                     "code": "MUST_CHANGE_PASSWORD"}
        )

    # CSRF: cookie-session mutations must carry the AJAX header.
    # API-key requests (no browser state) are exempt.
    if (principal["type"] == "session" and request.method not in _SAFE_METHODS
            and request.headers.get("X-Requested-With") != "XMLHttpRequest"):
        return JSONResponse(
            status_code=403,
            content={"error": "Missing X-Requested-With header (CSRF protection)"}
        )

    return await call_next(request)


# ============================================================================
# Application
# ============================================================================

# Lifespan context manager for startup and shutdown events
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifecycle."""
    # Record start time for uptime tracking
    set_server_start_time(time.time())

    logger.info("Cyber-Lighthouse Dashboard server starting...")
    logger.info(f"API documentation available at http://localhost:8000/docs")

    # Authentication: create the initial admin (random password printed once)
    # when no admin account exists yet, and purge stale sessions.
    removed = _auth_db.purge_expired_sessions()
    if removed:
        logger.info(f"Purged {removed} expired session(s)")
    bootstrap = ensure_admin_user(_auth_db)
    if bootstrap:
        logger.warning("First run detected — connect with the printed admin "
                       "credentials, the password change will be forced.")

    if API_KEY:
        logger.info("Legacy env API_KEY enabled (full machine access)")
    else:
        logger.info("No env API_KEY set — access via user sessions and "
                    "admin-managed API keys only")

    # NOTE: TaskQueue was removed from startup: nothing ever submitted tasks
    # to it (ai_tasks.py is called directly), so it only burned a polling thread.

    # Start background task scheduler (real-time monitoring + daily summaries)
    scheduler = get_scheduler()
    scheduler.start()
    logger.info("Task scheduler started (real-time monitoring + daily summary)")

    yield

    # Shutdown
    logger.info("Cyber-Lighthouse Dashboard server shutting down...")
    scheduler.stop()


# Create FastAPI app with lifespan
app = FastAPI(
    title="Cyber-Lighthouse Dashboard",
    description="Web dashboard for threat intelligence monitoring",
    version=get_version(),
    lifespan=lifespan,
)

# Add authentication middleware (runs first, before CORS)
app.middleware("http")(auth_middleware)

# CORS: same-origin by default. Only open to specific origins when explicitly
# configured (allow_origins=["*"] let any website reach the API from a browser).
_cors_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

# Include API routes
app.include_router(router)

# Mount static files directory
static_dir = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")


# ============================================================================
# Root and Health
# ============================================================================

@app.get("/")
async def root():
    """Serve the main dashboard page."""
    index_path = os.path.join(static_dir, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return {"message": "Cyber-Lighthouse Dashboard API"}


@app.get("/health")
async def health_check():
    """Health check endpoint with real dependency verification."""
    issues = []

    try:
        from database import Database
        db = Database()
        # Cheap probe: a COUNT(*) instead of loading every article into memory
        # (this endpoint is hit by the Docker healthcheck every 60s).
        with db._get_connection() as conn:
            conn.execute("SELECT COUNT(*) FROM articles").fetchone()
    except Exception as e:
        issues.append(f"Database error: {str(e)}")

    try:
        from cache import get_cache
        cache = get_cache()
        cache.get_stats()
    except Exception as e:
        issues.append(f"Cache error: {str(e)}")

    status = "healthy" if not issues else "degraded"

    return {
        "status": status,
        "service": "Cyber-Lighthouse Dashboard",
        "version": get_version(),
        "timestamp": datetime.now().isoformat(),
        "checks": {
            "database": "ok" if not any("Database" in i for i in issues) else "error",
            "cache": "ok" if not any("Cache" in i for i in issues) else "error",
        },
        "issues": issues
    }


# ============================================================================
# Task Scheduler API
# ============================================================================

class TaskTriggerRequest(BaseModel):
    """Request model for manual task trigger."""
    task: str  # "realtime" or "daily_summary"


@app.get("/api/tasks")
async def get_task_status():
    """Get status of background tasks (real-time monitoring and daily summary)."""
    try:
        scheduler = get_scheduler()
        return scheduler.get_status()
    except Exception as e:
        logger.error(f"Error getting task status: {e}")
        return {"error": str(e)}


@app.post("/api/tasks/trigger")
async def trigger_task(request: TaskTriggerRequest,
                       principal: dict = Depends(require_admin)):
    """Manually trigger a background task (admin only)."""
    try:
        scheduler = get_scheduler()

        if request.task == "realtime":
            result = scheduler.trigger_realtime_now()
            return {"message": "Real-time monitoring triggered", "result": result}
        elif request.task == "daily_summary":
            result = scheduler.trigger_daily_now()
            return {"message": "Daily summary triggered", "result": result}
        else:
            return JSONResponse(
                status_code=400,
                content={"error": f"Unknown task: {request.task}. Use 'realtime' or 'daily_summary'."}
            )
    except Exception as e:
        logger.error(f"Error triggering task: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


def main():
    """Main entry point."""
    import uvicorn

    logger.info("Starting Cyber-Lighthouse Dashboard server on http://localhost:8000")
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
        log_level=os.getenv("UVICORN_LOG_LEVEL", "info").lower(),
        timeout_keep_alive=5,       # Close idle connections after 5s
        limit_concurrency=100,      # Max concurrent connections
        backlog=128,               # Socket backlog size
    )


if __name__ == "__main__":
    main()
