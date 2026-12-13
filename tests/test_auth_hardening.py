"""
Tests for the auth hardening (run with maestro_backend on PYTHONPATH).

``auth.dependencies`` imports ``database.crud``, whose import chain pulls in the whole
research stack (torch etc.), so the database modules are replaced with small fakes here.
"""
import importlib
import os
import sys
import types

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

GOOD_KEY = "k" * 48


# --------------------------------------------------------------------------- security.py

@pytest.fixture
def security_module(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", GOOD_KEY)
    import auth.security as security
    importlib.reload(security)
    yield security
    importlib.reload(security)


@pytest.mark.parametrize("key", [
    None,
    "",
    "a_very_secret_key",
    "your-secret-key-change-this",
    "your-secret-key-here-change-in-production",
    "GENERATE_A_RANDOM_KEY_DO_NOT_USE_DEFAULT",
    "CHANGE_THIS_TO_SOMETHING_RANDOM_AND_LONG_ENOUGH_123",
    "short-but-random-31-chars-xxxxx",
])
def test_insecure_secret_keys_refused(security_module, monkeypatch, key):
    assert security_module.secret_key_problem(key) is not None
    monkeypatch.setattr(security_module, "SECRET_KEY", key)
    with pytest.raises(security_module.InsecureSecretKeyError) as exc:
        security_module.ensure_secret_key_configured()
    assert "setup-env" in str(exc.value)
    # Token signing must refuse too, not silently use a weak key
    with pytest.raises(security_module.InsecureSecretKeyError):
        security_module.create_access_token({"sub": "alice"})


def test_good_secret_key_round_trip(security_module):
    assert security_module.secret_key_problem(GOOD_KEY) is None
    token = security_module.create_access_token({"sub": "alice"})
    assert security_module.verify_token(token) == "alice"


def test_no_hardcoded_fallback(monkeypatch):
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    import auth.security as security
    try:
        importlib.reload(security)  # importing must not crash (doc-processor/CLI import it)
        assert security.SECRET_KEY is None
        with pytest.raises(security.InsecureSecretKeyError):
            security.ensure_secret_key_configured()
    finally:
        monkeypatch.setenv("JWT_SECRET_KEY", GOOD_KEY)
        importlib.reload(security)


def test_default_admin_password_detection(security_module):
    assert security_module.is_default_admin_password("admin123")
    assert security_module.is_default_admin_password("CHANGE_THIS_ADMIN_PASSWORD")
    assert not security_module.is_default_admin_password("a-unique-passphrase")


def test_password_policy(security_module):
    assert security_module.password_problem("short") is not None
    assert security_module.password_problem("") is not None
    assert security_module.password_problem("longenough") is None


# --------------------------------------------------------------------------- rate_limit.py

def test_sliding_window_limiter():
    from auth.rate_limit import SlidingWindowLimiter
    limiter = SlidingWindowLimiter(max_events=3, window_seconds=60)
    for i in range(3):
        assert limiter.retry_after("k", now=100.0 + i) == 0
        limiter.hit("k", now=100.0 + i)
    assert limiter.retry_after("k", now=103.0) > 0
    assert limiter.retry_after("other", now=103.0) == 0
    # Window slides: the first event expires at 160
    assert limiter.retry_after("k", now=161.0) == 0
    limiter.reset("k")
    assert limiter.retry_after("k", now=105.0) == 0


def test_client_ip_only_trusts_forwarded_header_from_private_peer():
    from auth.rate_limit import client_ip
    proxied = types.SimpleNamespace(client=types.SimpleNamespace(host="172.18.0.5"),
                                    headers={"x-real-ip": "203.0.113.9"})
    direct = types.SimpleNamespace(client=types.SimpleNamespace(host="8.8.8.8"),
                                   headers={"x-real-ip": "1.2.3.4"})
    assert client_ip(proxied) == "203.0.113.9"
    assert client_ip(direct) == "8.8.8.8"


# --------------------------------------------------------------------------- dependencies.py

class _FakeUser:
    def __init__(self, id, username, is_active=True, is_admin=False):
        self.id = id
        self.username = username
        self.is_active = is_active
        self.is_admin = is_admin


USERS = {
    "alice": _FakeUser(1, "alice"),
    "bob": _FakeUser(2, "bob"),
    "mallory": _FakeUser(3, "mallory", is_active=False),
}
MISSIONS = {"m-alice": 1, "m-bob": 2}


@pytest.fixture
def deps(monkeypatch):
    """Import auth.dependencies against fake database modules."""
    monkeypatch.setenv("JWT_SECRET_KEY", GOOD_KEY)
    import auth.security as security
    importlib.reload(security)

    fake_crud = types.ModuleType("database.crud")
    fake_crud.get_user_by_username = lambda db, username: USERS.get(username)

    def get_mission(db, mission_id, user_id):
        return object() if MISSIONS.get(mission_id) == user_id else None
    fake_crud.get_mission = get_mission

    fake_database = types.ModuleType("database.database")

    def get_db():
        yield None
    fake_database.get_db = get_db

    fake_models = types.ModuleType("database.models")
    fake_models.User = _FakeUser

    monkeypatch.setitem(sys.modules, "database.crud", fake_crud)
    monkeypatch.setitem(sys.modules, "database.database", fake_database)
    monkeypatch.setitem(sys.modules, "database.models", fake_models)
    # If another test already imported the real database package, `from database import crud`
    # reads the package attribute rather than sys.modules, so patch those too.
    database_pkg = sys.modules.get("database")
    if database_pkg is not None:
        monkeypatch.setattr(database_pkg, "crud", fake_crud, raising=False)
        monkeypatch.setattr(database_pkg, "database", fake_database, raising=False)
        monkeypatch.setattr(database_pkg, "models", fake_models, raising=False)
    monkeypatch.delitem(sys.modules, "auth.dependencies", raising=False)
    module = importlib.import_module("auth.dependencies")
    yield module, security
    sys.modules.pop("auth.dependencies", None)


@pytest.fixture
def client(deps):
    module, security = deps
    app = FastAPI()

    @app.get("/me")
    def me(user=Depends(module.get_current_user_from_cookie)):
        return {"user": user.username}

    @app.post("/action")
    def action(user=Depends(module.get_current_user_from_cookie)):
        return {"user": user.username}

    @app.get("/missions/{mission_id}/status")
    def status(mission_id: module.OwnedMissionId):
        return {"mission_id": mission_id}

    @app.post("/missions/{mission_id}/stop")
    def stop(mission_id: module.OwnedMissionId, round_num: int = 0):
        return {"mission_id": mission_id}

    return TestClient(app), security


def _token(security, user):
    return security.create_access_token({"sub": user})


def test_csrf_check_required_logic(deps):
    module, _ = deps
    assert module.csrf_check_required("POST", authenticated_via_header=False)
    assert module.csrf_check_required("delete", authenticated_via_header=False)
    assert not module.csrf_check_required("POST", authenticated_via_header=True)
    assert not module.csrf_check_required("GET", authenticated_via_header=False)


def test_cookie_auth_post_requires_csrf(client):
    c, security = client
    c.cookies.set("access_token", _token(security, "alice"))
    assert c.get("/me").status_code == 200  # GET needs no CSRF
    r = c.post("/action")
    assert r.status_code == 403 and "CSRF" in r.json()["detail"]
    c.cookies.set("csrf_token", "abc")
    assert c.post("/action", headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert c.post("/action", headers={"X-CSRF-Token": "abc"}).status_code == 200


def test_bearer_auth_post_is_csrf_exempt(client):
    c, security = client
    r = c.post("/action", headers={"Authorization": f"Bearer {_token(security, 'alice')}"})
    assert r.status_code == 200 and r.json() == {"user": "alice"}


def test_invalid_bearer_falls_back_to_cookie_and_then_needs_csrf(client):
    c, security = client
    c.cookies.set("access_token", _token(security, "alice"))
    r = c.post("/action", headers={"Authorization": "Bearer garbage"})
    assert r.status_code == 403


def test_inactive_user_rejected(client):
    c, security = client
    r = c.get("/me", headers={"Authorization": f"Bearer {_token(security, 'mallory')}"})
    assert r.status_code == 401


def test_unauthenticated_rejected(client):
    c, _ = client
    assert c.get("/me").status_code == 401


def test_owned_mission_dependency(client):
    c, security = client
    alice = {"Authorization": f"Bearer {_token(security, 'alice')}"}
    assert c.get("/missions/m-alice/status", headers=alice).json() == {"mission_id": "m-alice"}
    # Someone else's mission and a missing mission look identical
    other = c.get("/missions/m-bob/status", headers=alice)
    missing = c.get("/missions/nope/status", headers=alice)
    assert other.status_code == missing.status_code == 404
    assert other.json() == missing.json()
    assert c.post("/missions/m-bob/stop", headers=alice).status_code == 404
    assert c.post("/missions/m-alice/stop", headers=alice).status_code == 200
    assert c.get("/missions/m-alice/status").status_code == 401


def _ws(headers=None, cookies=None, query=None):
    return types.SimpleNamespace(headers=headers or {}, cookies=cookies or {}, query_params=query or {})


def test_websocket_token_origin_check(deps, monkeypatch):
    module, _ = deps
    monkeypatch.delenv("CORS_ALLOWED_ORIGINS", raising=False)
    cookie = {"access_token": "tok"}
    # Query token always wins
    assert module.get_websocket_token(_ws(query={"token": "q"}, headers={"origin": "https://evil.example"})) == "q"
    # Same host (nginx strips the port from Host) -> cookie accepted
    assert module.get_websocket_token(_ws(cookies=cookie, headers={"origin": "http://maestro.lan:3030", "host": "maestro.lan"})) == "tok"
    # No Origin (non-browser client) -> accepted
    assert module.get_websocket_token(_ws(cookies=cookie, headers={"host": "maestro.lan"})) == "tok"
    # Cross-site page -> cookie ignored
    assert module.get_websocket_token(_ws(cookies=cookie, headers={"origin": "https://evil.example", "host": "maestro.lan"})) is None
    # Explicitly configured origin -> accepted
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://ui.example.com")
    assert module.get_websocket_token(_ws(cookies=cookie, headers={"origin": "https://ui.example.com", "host": "api.example.com"})) == "tok"
