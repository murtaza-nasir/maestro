"""Tests for maestro_backend/auth/internal_token.py (run with maestro_backend on PYTHONPATH)."""
import pytest

import auth.internal_token as internal_token


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.delenv("INTERNAL_API_TOKEN", raising=False)
    monkeypatch.setenv("INTERNAL_API_TOKEN_FILE", str(tmp_path / "data" / ".internal_api_token"))
    monkeypatch.setattr(internal_token, "_cached_token", None)
    yield tmp_path


def test_file_token_is_shared_between_processes(isolated):
    first = internal_token.get_internal_api_token()
    assert len(first) >= 32
    # A second process (simulated by clearing the cache) reads the same file
    internal_token._cached_token = None
    assert internal_token.get_internal_api_token() == first
    assert (isolated / "data" / ".internal_api_token").read_text().strip() == first
    # No temp files left behind
    assert [p.name for p in (isolated / "data").iterdir()] == [".internal_api_token"]


def test_env_token_wins(monkeypatch):
    monkeypatch.setenv("INTERNAL_API_TOKEN", "from-env")
    assert internal_token.get_internal_api_token() == "from-env"
    assert internal_token.internal_auth_headers() == {"X-Internal-Token": "from-env"}


def test_validation():
    token = internal_token.get_internal_api_token()
    assert internal_token.is_valid_internal_token(token)
    assert not internal_token.is_valid_internal_token(token + "x")
    assert not internal_token.is_valid_internal_token("")
    assert not internal_token.is_valid_internal_token(None)
