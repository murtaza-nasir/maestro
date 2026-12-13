"""
Tests for API-key masking and outbound URL checks in maestro_backend/api/settings.py
(run with maestro_backend on PYTHONPATH). Heavy imports (database, research stack) are stubbed.
"""
import importlib
import sys
import types

import httpx
import pytest
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict


@pytest.fixture
def settings_api(monkeypatch):
    fake_schemas = types.ModuleType("api.schemas")
    fake_schemas.BaseModel = BaseModel

    class GlobalUserSettings(BaseModel):
        model_config = ConfigDict(extra="allow")

    class AppearanceSettings(BaseModel):
        theme: str = "light"
        color_scheme: str = "default"

    class UserProfile(BaseModel):
        full_name: str = None

    fake_schemas.GlobalUserSettings = GlobalUserSettings
    fake_schemas.AppearanceSettings = AppearanceSettings
    fake_schemas.UserProfile = UserProfile
    fake_schemas.UserProfileUpdate = UserProfile

    fake_deps = types.ModuleType("auth.dependencies")
    fake_deps.get_current_user_from_cookie = lambda: None
    fake_db = types.ModuleType("database.database")
    fake_db.get_db = lambda: None
    fake_models = types.ModuleType("database.models")
    fake_models.User = object
    fake_crud = types.ModuleType("database.crud")

    for name, mod in {
        "api.schemas": fake_schemas,
        "auth.dependencies": fake_deps,
        "database.database": fake_db,
        "database.models": fake_models,
        "database.crud": fake_crud,
    }.items():
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delitem(sys.modules, "api.settings", raising=False)
    module = importlib.import_module("api.settings")
    yield module
    sys.modules.pop("api.settings", None)


STORED = {
    "ai_endpoints": {
        "providers": {
            "openrouter": {"enabled": True, "api_key": "sk-or-v1-aaaaaaaaaaaa1111", "base_url": "https://openrouter.ai/api/v1/"},
            "custom": {"enabled": False, "api_key": None, "base_url": "http://192.168.1.20:11434/v1/"},
        },
        "advanced_models": {
            "fast": {"provider": "openrouter", "api_key": "sk-or-v1-aaaaaaaaaaaa1111", "model_name": "x"},
        },
    },
    "search": {"provider": "tavily", "tavily_api_key": "tvly-bbbbbbbbbbbb2222", "searxng_base_url": None},
}


def test_mask_hides_keys(settings_api):
    masked = settings_api.mask_settings_secrets(STORED)
    assert masked["ai_endpoints"]["providers"]["openrouter"]["api_key"] == "••••1111"
    assert masked["search"]["tavily_api_key"] == "••••2222"
    assert masked["ai_endpoints"]["providers"]["custom"]["api_key"] is None
    # Original is untouched
    assert STORED["ai_endpoints"]["providers"]["openrouter"]["api_key"].startswith("sk-or")
    assert settings_api.mask_api_key("short") == "••••"


def test_masked_round_trip_keeps_keys(settings_api):
    incoming = settings_api.mask_settings_secrets(STORED)
    # The UI copies the (masked) provider key into another model slot, and sets a new key elsewhere
    incoming["ai_endpoints"]["advanced_models"]["mid"] = {
        "provider": "openrouter",
        "api_key": incoming["ai_endpoints"]["providers"]["openrouter"]["api_key"],
    }
    incoming["search"]["linkup_api_key"] = "new-linkup-key"
    settings_api.restore_masked_secrets(incoming, STORED)
    assert incoming["ai_endpoints"]["providers"]["openrouter"]["api_key"] == "sk-or-v1-aaaaaaaaaaaa1111"
    assert incoming["ai_endpoints"]["advanced_models"]["mid"]["api_key"] == "sk-or-v1-aaaaaaaaaaaa1111"
    assert incoming["search"]["tavily_api_key"] == "tvly-bbbbbbbbbbbb2222"
    assert incoming["search"]["linkup_api_key"] == "new-linkup-key"


def test_resolve_api_key(settings_api):
    masked = settings_api.mask_api_key("sk-or-v1-aaaaaaaaaaaa1111")
    assert settings_api.resolve_api_key(masked, "openrouter", STORED) == "sk-or-v1-aaaaaaaaaaaa1111"
    assert settings_api.resolve_api_key("plain-key", "openrouter", STORED) == "plain-key"
    with pytest.raises(HTTPException) as exc:
        settings_api.resolve_api_key("••••9999", "openrouter", STORED)
    assert exc.value.status_code == 400


def test_settings_url_validation(settings_api, monkeypatch):
    import socket

    def fake_getaddrinfo(host, *a, **k):
        table = {"openrouter.ai": "104.18.2.115", "llm.lan": "192.168.1.20", "localhost": "127.0.0.1"}
        if host in table:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (table[host], 0))]
        try:
            socket.inet_aton(host)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (host, 0))]
        except OSError:
            raise socket.gaierror("nope")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    ok = {"ai_endpoints": {"providers": {
        "openrouter": {"base_url": "https://openrouter.ai/api/v1"},
        "custom": {"base_url": "http://llm.lan:11434/v1"},
        "local": {"base_url": "localhost:8000/v1"},
        "offline": {"base_url": "https://unresolvable.example/v1"},  # allowed at save time
    }}, "search": {"searxng_base_url": "http://192.168.1.30:8080"}}
    settings_api._validate_settings_urls(ok)

    for bad in ("http://169.254.169.254/latest/", "http://maestro-postgres:5432/", "169.254.170.2/v1"):
        with pytest.raises(HTTPException) as exc:
            settings_api._validate_settings_urls({"search": {"searxng_base_url": bad}})
        assert exc.value.status_code == 400
    # At fetch time unresolvable hosts are refused too
    with pytest.raises(HTTPException):
        settings_api._check_outbound_url("https://unresolvable.example/v1/models")


def test_upstream_error_is_summarized(settings_api):
    html = httpx.Response(500, text="<html><body><h1>Internal secret page</h1>" + "x" * 500 + "</body></html>")
    err = settings_api._upstream_http_error("Connection failed", html)
    assert err.status_code == 502
    assert "<" not in err.detail and "secret" not in err.detail

    js = httpx.Response(401, json={"error": {"message": "Invalid API key " + "y" * 400}})
    err = settings_api._upstream_http_error("Connection failed", js)
    assert err.status_code == 401
    assert "Invalid API key" in err.detail and len(err.detail) < 300

    redirect = httpx.Response(302, headers={"Location": "http://10.0.0.1/"})
    assert settings_api._upstream_http_error("x", redirect).status_code == 502
