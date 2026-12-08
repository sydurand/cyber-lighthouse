"""Tests for admin-managed API keys (creation, roles, revocation, expiry)."""
import pytest
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient

import server as server_module
import api.auth as api_auth
import api.admin as api_admin
from auth import ensure_admin_user, generate_api_key, hash_password, login_rate_limiter
from config import Config
from database import Database

STRONG = "Sup3r-Secret!"
XRX = {"X-Requested-With": "XMLHttpRequest"}


@pytest.fixture
def keys_db(temp_db):
    return Database(db_file=temp_db)


@pytest.fixture
def admin_client(keys_db, monkeypatch):
    """Authenticated admin session (forced change already done)."""
    monkeypatch.setattr(server_module, "_auth_db", keys_db)
    monkeypatch.setattr(api_auth, "db", keys_db)
    monkeypatch.setattr(api_admin, "db", keys_db)
    monkeypatch.setattr(server_module, "API_KEY", "", raising=False)
    monkeypatch.setattr(Config, "BOOTSTRAP_ADMIN_USERNAME", "admin", raising=False)
    login_rate_limiter._failures.clear()

    client = TestClient(server_module.app)
    _, pwd = ensure_admin_user(keys_db)
    client.post("/api/auth/login", json={"username": "admin", "password": pwd})
    client.post("/api/auth/password",
                json={"current_password": pwd, "new_password": STRONG}, headers=XRX)
    return client


@pytest.fixture
def env_key_client(keys_db, admin_client, monkeypatch):
    """Same admin, but authenticating with the legacy env API_KEY."""
    monkeypatch.setattr(server_module, "API_KEY", "legacy-env-key")
    admin_client.headers["X-API-Key"] = "legacy-env-key"
    return admin_client


class TestApiKeyLifecycle:
    def test_create_returns_secret_once(self, env_key_client, keys_db):
        r = env_key_client.post("/api/admin/api-keys",
                                json={"name": "ci-export", "role": "admin"})
        assert r.status_code == 200
        body = r.json()
        assert body["key"].startswith("clh_")
        assert "once" in body["warning"].lower()

        # The list never exposes the secret or its hash
        listed = env_key_client.get("/api/admin/api-keys").json()
        match = [k for k in listed["api_keys"] if k["name"] == "ci-export"][0]
        assert "key" not in match and "key_hash" not in match
        assert match["key_prefix"].startswith("clh_")
        assert body["key"] not in str(listed)

        # DB stores only the hash
        with keys_db._get_connection() as conn:
            row = conn.execute("SELECT key_hash, key_prefix FROM api_keys WHERE id = ?",
                               (body["api_key"]["id"],)).fetchone()
        assert row[0] != body["key"]
        assert len(row[0]) == 64  # sha256 hex
        assert body["key"].startswith(row[1][:len("clh_")])  # prefix matches the secret

    def test_key_authenticates_with_its_role(self, env_key_client):
        r = env_key_client.post("/api/admin/api-keys",
                                json={"name": "analyst", "role": "user"})
        key = r.json()["key"]

        anon = TestClient(server_module.app)
        headers = {"X-API-Key": key}
        # 'user' role: dashboard reads OK, admin endpoints forbidden
        assert anon.get("/api/alerts", headers=headers).status_code == 200
        assert anon.get("/api/admin/users", headers=headers).status_code == 403
        assert anon.post("/api/tasks/trigger", headers=headers,
                         json={"task": "realtime"}).status_code == 403

        r = env_key_client.post("/api/admin/api-keys",
                                json={"name": "automation", "role": "admin"})
        admin_key = r.json()["key"]
        anon2 = TestClient(server_module.app)
        h2 = {"X-API-Key": admin_key}
        assert anon2.get("/api/admin/users", headers=h2).status_code == 200

    def test_env_key_still_grants_full_access(self, env_key_client):
        anon = TestClient(server_module.app)
        r = anon.get("/api/admin/users", headers={"X-API-Key": "legacy-env-key"})
        assert r.status_code == 200

    def test_deactivate_revokes_immediately(self, env_key_client):
        r = env_key_client.post("/api/admin/api-keys", json={"name": "temp"})
        key_id, key = r.json()["api_key"]["id"], r.json()["key"]
        anon = TestClient(server_module.app)
        assert anon.get("/api/alerts", headers={"X-API-Key": key}).status_code == 200

        assert env_key_client.put(f"/api/admin/api-keys/{key_id}",
                                  json={"is_active": False}).status_code == 200
        assert anon.get("/api/alerts", headers={"X-API-Key": key}).status_code == 401

        # Reactivation works again
        env_key_client.put(f"/api/admin/api-keys/{key_id}", json={"is_active": True})
        assert anon.get("/api/alerts", headers={"X-API-Key": key}).status_code == 200

    def test_delete_revokes_permanently(self, env_key_client):
        r = env_key_client.post("/api/admin/api-keys", json={"name": "doomed"})
        key_id, key = r.json()["api_key"]["id"], r.json()["key"]
        assert env_key_client.delete(f"/api/admin/api-keys/{key_id}").status_code == 200
        anon = TestClient(server_module.app)
        assert anon.get("/api/alerts", headers={"X-API-Key": key}).status_code == 401
        # Gone from the list
        ids = [k["id"] for k in env_key_client.get("/api/admin/api-keys").json()["api_keys"]]
        assert key_id not in ids

    def test_expired_key_rejected(self, keys_db, admin_client):
        # admin_client ensures server/api modules are wired to keys_db
        full_key, key_hash, prefix = generate_api_key()
        past = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
        keys_db.create_api_key("stale", key_hash, prefix, role="admin", expires_at=past)
        anon = TestClient(server_module.app)
        assert anon.get("/api/alerts", headers={"X-API-Key": full_key}).status_code == 401

    def test_unknown_key_rejected(self, env_key_client):
        anon = TestClient(server_module.app)
        assert anon.get("/api/alerts", headers={"X-API-Key": "clh_garbage"}).status_code == 401

    def test_invalid_create_payloads(self, env_key_client):
        assert env_key_client.post("/api/admin/api-keys", json={"name": ""}).status_code == 400
        assert env_key_client.post("/api/admin/api-keys",
                                   json={"name": "x", "role": "wizard"}).status_code == 400
        assert env_key_client.post("/api/admin/api-keys",
                                   json={"name": "x", "expires_in_days": 0}).status_code == 400


class TestApiKeyAccessControl:
    def test_non_admin_cannot_manage_keys(self, keys_db, admin_client):
        keys_db.create_user("viewer", hash_password(STRONG), role="user")
        viewer = TestClient(server_module.app)
        viewer.post("/api/auth/login", json={"username": "viewer", "password": STRONG})
        assert viewer.get("/api/admin/api-keys").status_code == 403
        assert viewer.post("/api/admin/api-keys", json={"name": "nope"}).status_code == 403

    def test_env_key_enabled_flag(self, keys_db, admin_client, monkeypatch):
        # api/admin reads the env var at request time (same source as startup)
        monkeypatch.delenv("API_KEY", raising=False)
        assert admin_client.get("/api/admin/api-keys").json()["env_key_enabled"] is False
        monkeypatch.setenv("API_KEY", "legacy-env-key")
        assert admin_client.get("/api/admin/api-keys").json()["env_key_enabled"] is True
