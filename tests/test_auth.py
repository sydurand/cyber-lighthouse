"""Tests for authentication: hashing, bootstrap, login flow, roles, guards."""
import pytest
from fastapi.testclient import TestClient

import server as server_module
import api.auth as api_auth
import api.admin as api_admin
from auth import (
    ensure_admin_user, hash_password, login_rate_limiter, password_policy_error,
    username_error, validate_email, verify_password,
)
from config import Config
from database import Database

STRONG = "Sup3r-Secret!"
ANOTHER = "An0ther-Secret!"
XRX = {"X-Requested-With": "XMLHttpRequest"}


@pytest.fixture
def temp_auth_db(temp_db):
    """Database on the temp file from conftest (all auth tables created)."""
    return Database(db_file=temp_db)


@pytest.fixture
def client(temp_auth_db, monkeypatch):
    """TestClient wired to the temp DB; no lifespan => no scheduler threads."""
    monkeypatch.setattr(server_module, "_auth_db", temp_auth_db)
    monkeypatch.setattr(api_auth, "db", temp_auth_db)
    monkeypatch.setattr(api_admin, "db", temp_auth_db)
    monkeypatch.setattr(server_module, "API_KEY", "", raising=False)
    monkeypatch.setattr(Config, "SECURE_COOKIES", False, raising=False)
    monkeypatch.setattr(Config, "BOOTSTRAP_ADMIN_USERNAME", "admin", raising=False)
    login_rate_limiter._failures.clear()
    return TestClient(server_module.app)


def bootstrap_admin(db):
    return ensure_admin_user(db)


# ============================================================================
# Unit: password hashing (mandatory salt)
# ============================================================================

class TestPasswordHashing:
    def test_mandatory_random_salt_unique_per_hash(self):
        h1 = hash_password("same-password")
        h2 = hash_password("same-password")
        # Same password -> different salt -> different stored hash
        assert h1 != h2
        assert h1.startswith("pbkdf2_sha256$600000$")
        algo, iters, salt_hex, hash_hex = h1.split("$")
        assert int(iters) == 600_000
        assert len(bytes.fromhex(salt_hex)) == 16  # salt always present, 16 bytes
        assert len(bytes.fromhex(hash_hex)) == 32

    def test_verify_password(self):
        h = hash_password(STRONG)
        assert verify_password(STRONG, h)
        assert not verify_password("wrong-password", h)

    def test_verify_garbage_is_rejected(self):
        assert not verify_password("x", "")
        assert not verify_password("x", None)
        assert not verify_password("x", "not-a-hash")
        assert not verify_password("x", "unknown_algo$1$deadbeef$cafe")

    def test_hash_empty_password_raises(self):
        with pytest.raises(ValueError):
            hash_password("")

    def test_password_policy(self):
        assert password_policy_error("short") is not None
        assert password_policy_error("") is not None
        assert password_policy_error(STRONG) is None


class TestValidation:
    def test_username_rules(self):
        assert username_error("good_user-1") is None
        assert username_error("ab") is not None        # too short
        assert username_error("_bad") is not None      # must start alnum
        assert username_error("has space") is not None
        assert username_error("") is not None

    def test_email_optional_but_checked(self):
        assert validate_email(None)
        assert validate_email("")
        assert validate_email("a@b.co")
        assert not validate_email("nope@nope")
        assert not validate_email("not-an-email")


# ============================================================================
# Unit: login rate limiter
# ============================================================================

class TestRateLimiter:
    def test_lockout_after_max_failures_and_reset_on_success(self):
        limiter = type(login_rate_limiter)(max_attempts=3, base_lockout_seconds=60)
        assert limiter.locked_seconds("u1") == 0
        for _ in range(2):
            limiter.record_failure("u1")
        assert limiter.locked_seconds("u1") == 0     # below threshold
        limiter.record_failure("u1")
        assert limiter.locked_seconds("u1") > 0      # locked
        limiter.record_success("u1")
        assert limiter.locked_seconds("u1") == 0     # cleared


# ============================================================================
# Unit: admin bootstrap
# ============================================================================

class TestBootstrap:
    def test_creates_admin_once_and_prints_password(self, temp_auth_db, capsys):
        result = bootstrap_admin(temp_auth_db)
        assert result is not None
        username, password = result
        assert username == "admin"
        out = capsys.readouterr().out
        assert "INITIAL ADMIN ACCOUNT" in out
        assert password in out  # printed once to stdout

        user = temp_auth_db.get_user_by_username("admin")
        assert user["role"] == "admin"
        assert user["must_change_password"] == 1
        assert verify_password(password, user["password_hash"])

        # Second startup: admin exists -> no re-creation, nothing printed
        assert bootstrap_admin(temp_auth_db) is None
        assert "INITIAL ADMIN ACCOUNT" not in capsys.readouterr().out


# ============================================================================
# Integration: login / forced change / CSRF / logout
# ============================================================================

class TestAuthFlow:
    def test_api_requires_authentication(self, client):
        assert client.get("/api/alerts").status_code == 401
        assert client.get("/api/admin/users").status_code == 401

    def test_health_stays_public(self, client):
        assert client.get("/health").status_code == 200

    def test_login_wrong_password_401(self, client, temp_auth_db):
        _, pwd = bootstrap_admin(temp_auth_db)
        r = client.post("/api/auth/login",
                        json={"username": "admin", "password": "bad-password"})
        assert r.status_code == 401

    def test_login_bruteforce_lockout(self, client, temp_auth_db):
        _, pwd = bootstrap_admin(temp_auth_db)
        for _ in range(5):
            client.post("/api/auth/login",
                        json={"username": "admin", "password": "bad"})
        r = client.post("/api/auth/login",
                        json={"username": "admin", "password": pwd})
        assert r.status_code == 429  # locked despite correct password

    def test_forced_password_change_flow(self, client, temp_auth_db):
        _, pwd = bootstrap_admin(temp_auth_db)
        hash_before = temp_auth_db.get_user_by_username("admin")["password_hash"]
        r = client.post("/api/auth/login",
                        json={"username": "admin", "password": pwd})
        assert r.status_code == 200
        assert r.json()["must_change_password"] is True
        assert client.cookies.get("clh_session")

        # Pending forced change: dashboard data is blocked...
        blocked = client.get("/api/alerts")
        assert blocked.status_code == 403
        assert blocked.json()["code"] == "MUST_CHANGE_PASSWORD"
        # ...but profile-security endpoints are reachable
        assert client.get("/api/auth/me").status_code == 200

        # Mutation without CSRF header -> 403
        r_csrf = client.post("/api/auth/password",
                             json={"current_password": pwd, "new_password": STRONG})
        assert r_csrf.status_code == 403

        # Proper change (fresh salt generated by hash_password)
        r2 = client.post("/api/auth/password",
                         json={"current_password": pwd, "new_password": STRONG},
                         headers=XRX)
        assert r2.status_code == 200
        assert r2.json()["user"]["must_change_password"] is False
        # Stored hash + salt fully replaced by the change
        hash_after = temp_auth_db.get_user_by_username("admin")["password_hash"]
        assert hash_after != hash_before
        assert verify_password(STRONG, hash_after)

        # Dashboard now accessible; old password no longer works
        assert client.get("/api/alerts").status_code == 200
        client2 = TestClient(server_module.app)
        assert client2.post("/api/auth/login",
                            json={"username": "admin", "password": pwd}).status_code == 401

    def test_password_change_requires_policy_and_diff(self, client, temp_auth_db):
        _, pwd = bootstrap_admin(temp_auth_db)
        client.post("/api/auth/login",
                    json={"username": "admin", "password": pwd})
        # Same as current
        r = client.post("/api/auth/password",
                        json={"current_password": pwd, "new_password": pwd},
                        headers=XRX)
        assert r.status_code == 400
        # Too short
        r = client.post("/api/auth/password",
                        json={"current_password": pwd, "new_password": "short"},
                        headers=XRX)
        assert r.status_code == 400
        # Wrong current
        r = client.post("/api/auth/password",
                        json={"current_password": "not-it", "new_password": STRONG},
                        headers=XRX)
        assert r.status_code == 400

    def test_logout_revokes_session(self, client, temp_auth_db):
        _, pwd = bootstrap_admin(temp_auth_db)
        client.post("/api/auth/login", json={"username": "admin", "password": pwd})
        client.post("/api/auth/password",
                    json={"current_password": pwd, "new_password": STRONG},
                    headers=XRX)
        assert client.post("/api/auth/logout", headers=XRX).status_code == 200
        assert client.get("/api/alerts").status_code == 401


# ============================================================================
# Integration: admin user management
# ============================================================================

class TestAdminUsers:
    @pytest.fixture
    def admin(self, client, temp_auth_db):
        _, pwd = bootstrap_admin(temp_auth_db)
        client.post("/api/auth/login", json={"username": "admin", "password": pwd})
        client.post("/api/auth/password",
                    json={"current_password": pwd, "new_password": STRONG},
                    headers=XRX)
        # The real frontend always sends this header on mutations (CSRF guard)
        client.headers.update(XRX)
        return client

    def test_create_user_generated_password_shown_once(self, admin, temp_auth_db):
        r = admin.post("/api/admin/users", json={"username": "alice", "role": "user"})
        assert r.status_code == 200
        body = r.json()
        assert body["password"] and body["warning"]
        assert "once" in body["warning"].lower()
        # Listed users never expose the password or its hash
        listed = admin.get("/api/admin/users").json()["users"]
        alice = [u for u in listed if u["username"] == "alice"][0]
        assert "password" not in alice and "password_hash" not in alice
        assert alice["must_change_password"] is True
        stored = temp_auth_db.get_user_by_username("alice")
        assert verify_password(body["password"], stored["password_hash"])

    def test_new_user_login_forced_change(self, admin):
        r = admin.post("/api/admin/users", json={"username": "bob"})
        generated = r.json()["password"]
        bob = TestClient(server_module.app)
        r2 = bob.post("/api/auth/login",
                      json={"username": "bob", "password": generated})
        assert r2.status_code == 200 and r2.json()["must_change_password"]

    def test_user_role_guards(self, admin):
        r = admin.post("/api/admin/users",
                       json={"username": "carol", "password": ANOTHER})
        assert r.status_code == 200
        carol = TestClient(server_module.app)
        carol.post("/api/auth/login",
                   json={"username": "carol", "password": ANOTHER})
        # 'user' cannot access admin endpoints
        assert carol.get("/api/admin/users").status_code == 403
        assert carol.post("/api/admin/users", json={"username": "mallory"}).status_code == 403
        assert carol.post("/api/tasks/trigger", json={"task": "realtime"}).status_code == 403
        # ...but standard dashboard reads are OK
        assert carol.get("/api/alerts").status_code == 200

    def test_last_admin_cannot_be_removed_or_demoted(self, admin, temp_auth_db):
        admin_id = temp_auth_db.get_user_by_username("admin")["id"]
        assert admin.put(f"/api/admin/users/{admin_id}",
                         json={"role": "user"}, headers=XRX).status_code == 400
        assert admin.delete(f"/api/admin/users/{admin_id}").status_code == 400
        assert admin.put(f"/api/admin/users/{admin_id}",
                         json={"is_active": False}, headers=XRX).status_code == 400

    def test_second_admin_can_be_deleted(self, admin, temp_auth_db):
        r = admin.post("/api/admin/users",
                       json={"username": "root2", "role": "admin",
                             "password": ANOTHER})
        rid = r.json()["user"]["id"]
        assert admin.delete(f"/api/admin/users/{rid}").status_code == 200

    def test_reset_password_revokes_sessions(self, admin, temp_auth_db):
        r = admin.post("/api/admin/users",
                       json={"username": "dave", "password": ANOTHER})
        uid = r.json()["user"]["id"]
        dave = TestClient(server_module.app)
        dave.post("/api/auth/login", json={"username": "dave", "password": ANOTHER})
        assert dave.get("/api/alerts").status_code == 200
        # Admin resets -> generated once + forced change + sessions revoked
        reset = admin.post(f"/api/admin/users/{uid}/reset-password")
        assert reset.status_code == 200
        assert reset.json()["password"]
        assert dave.get("/api/alerts").status_code == 401

    def test_duplicate_username_conflict(self, admin):
        assert admin.post("/api/admin/users",
                          json={"username": "eve"}).status_code == 200
        assert admin.post("/api/admin/users",
                          json={"username": "eve"}).status_code == 409

    def test_invalid_inputs(self, admin):
        assert admin.post("/api/admin/users",
                          json={"username": "x"}).status_code == 400
        assert admin.post("/api/admin/users",
                          json={"username": "ok", "role": "wizard"}).status_code == 400
        assert admin.post("/api/admin/users",
                          json={"username": "ok2", "password": "short"}).status_code == 400
