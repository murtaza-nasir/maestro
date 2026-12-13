"""Tests for maestro_backend/utils/url_guard.py (run with maestro_backend on PYTHONPATH)."""
import socket

import pytest

from utils import url_guard
from utils.url_guard import (
    POLICY_PRIVATE_OK,
    POLICY_PUBLIC,
    UnsafeURLError,
    is_safe_url,
    safe_requests_get,
    validate_outbound_url,
)


def _fake_resolver(mapping):
    import ipaddress

    def fake_getaddrinfo(host, *args, **kwargs):
        try:
            ipaddress.ip_address(host)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (host, 0))]
        except ValueError:
            pass
        if host not in mapping:
            raise socket.gaierror("not found")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0)) for ip in mapping[host]]
    return fake_getaddrinfo


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch):
    monkeypatch.delenv("MAESTRO_ALLOW_PRIVATE_FETCH", raising=False)
    monkeypatch.delenv("MAESTRO_BLOCKED_HOSTS", raising=False)
    monkeypatch.setattr(url_guard.socket, "getaddrinfo", _fake_resolver({
        "example.com": ["93.184.216.34"],
        "lan-llm": ["10.0.0.5"],
        "localhost": ["127.0.0.1"],
        "metadata-alias": ["169.254.169.254"],
        "mixed": ["93.184.216.34", "10.0.0.5"],
        "mapped": ["::ffff:127.0.0.1"],
    }))


def test_public_host_allowed():
    assert validate_outbound_url("https://example.com/page") == "https://example.com/page"


@pytest.mark.parametrize("url", [
    "http://lan-llm:11434/v1",
    "http://localhost:8000/api",
    "http://metadata-alias/latest/meta-data/",
    "http://mixed/",
    "http://mapped/",
    "http://127.0.0.1/",
    "http://[::1]/",
])
def test_public_policy_blocks_internal(url):
    with pytest.raises(UnsafeURLError):
        validate_outbound_url(url, POLICY_PUBLIC)


def test_private_ok_allows_lan_and_loopback():
    assert is_safe_url("http://lan-llm:11434/v1", POLICY_PRIVATE_OK)
    assert is_safe_url("http://localhost:11434/v1", POLICY_PRIVATE_OK)


def test_private_ok_still_blocks_metadata_and_service_names():
    assert not is_safe_url("http://metadata-alias/", POLICY_PRIVATE_OK)
    assert not is_safe_url("http://postgres:5432/", POLICY_PRIVATE_OK)
    assert not is_safe_url("http://maestro-backend:8000/api", POLICY_PRIVATE_OK)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "gopher://example.com/", "ftp://example.com/", "", "http://"])
def test_bad_schemes_and_empty(url):
    assert not is_safe_url(url)


def test_env_override_allows_private(monkeypatch):
    monkeypatch.setenv("MAESTRO_ALLOW_PRIVATE_FETCH", "true")
    assert is_safe_url("http://lan-llm/", POLICY_PUBLIC)
    assert not is_safe_url("http://metadata-alias/", POLICY_PUBLIC)


def test_extra_blocked_hosts(monkeypatch):
    monkeypatch.setenv("MAESTRO_BLOCKED_HOSTS", "example.com")
    assert not is_safe_url("https://example.com/")


class _Resp:
    def __init__(self, status, location=None):
        self.status_code = status
        self.headers = {"Location": location} if location else {}
        self.is_redirect = status in (301, 302, 303, 307, 308) and location is not None

    def close(self):
        pass


class _Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        assert kwargs.get("allow_redirects") is False
        self.calls.append(url)
        return self.responses.pop(0)


def test_redirect_to_internal_is_blocked():
    session = _Session([_Resp(302, "http://lan-llm/secret")])
    with pytest.raises(UnsafeURLError):
        safe_requests_get(session, "https://example.com/start")
    assert session.calls == ["https://example.com/start"]


def test_redirect_to_public_is_followed():
    session = _Session([_Resp(301, "/next"), _Resp(200)])
    resp = safe_requests_get(session, "https://example.com/start")
    assert resp.status_code == 200
    assert session.calls == ["https://example.com/start", "https://example.com/next"]


def test_redirect_loop_limit():
    session = _Session([_Resp(302, "/a")] * 10)
    with pytest.raises(UnsafeURLError):
        safe_requests_get(session, "https://example.com/", max_redirects=3)
