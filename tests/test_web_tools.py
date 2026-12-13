"""Pure-logic tests for the web fetch/search/arXiv tools (no network)."""
import asyncio
import importlib
import sys
from unittest.mock import MagicMock

import pytest

# The tools package pulls in the RAG stack (torch, FlagEmbedding...) which these tests don't need.
for _heavy in ("torch", "FlagEmbedding", "tqdm", "marker", "sentence_transformers"):
    try:
        importlib.import_module(_heavy)
    except ImportError:
        sys.modules[_heavy] = MagicMock()

from ai_researcher.agentic_layer.tools import web_page_fetcher_tool as wf
from ai_researcher.agentic_layer.tools import arxiv_fetcher_tool as ax
from ai_researcher.agentic_layer.tools import web_search_tool as ws


# --- web_page_fetcher ---------------------------------------------------------------------

def test_decode_prefers_declared_charset_then_utf8():
    text = "caf\u00e9 \u2014 na\u00efve"
    assert wf.decode_html_bytes(text.encode("utf-8"), "text/html") == text           # no charset: not latin-1
    assert wf.decode_html_bytes(text.encode("latin-1", "ignore").replace(b"\xe2", b""), "text/html; charset=iso-8859-1")
    meta = b'<html><head><meta charset="windows-1252"></head>caf\xe9</html>'
    assert "caf\u00e9" in wf.decode_html_bytes(meta, "text/html")


class _FakeResponse:
    def __init__(self, chunks, headers=None, status=200):
        self._chunks, self.headers, self.status_code = chunks, headers or {}, status
        self.closed = False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http error")

    def iter_content(self, chunk_size=0):
        yield from self._chunks

    def close(self):
        self.closed = True


def test_download_limited_stops_at_cap(monkeypatch):
    resp = _FakeResponse([b"a" * 600, b"b" * 600], {"Content-Type": "text/html"})
    monkeypatch.setattr(wf, "safe_requests_get", lambda *a, **k: resp)
    with pytest.raises(wf.ContentTooLargeError):
        wf.download_limited(object(), "http://x", max_bytes=1000)
    assert resp.closed


def test_download_limited_rejects_declared_length(monkeypatch):
    resp = _FakeResponse([b"x"], {"Content-Length": "999999"})
    monkeypatch.setattr(wf, "safe_requests_get", lambda *a, **k: resp)
    with pytest.raises(wf.ContentTooLargeError):
        wf.download_limited(object(), "http://x", max_bytes=1000)


def test_download_limited_ok(monkeypatch):
    resp = _FakeResponse([b"ab", b"cd"], {"Content-Type": "Text/HTML"})
    monkeypatch.setattr(wf, "safe_requests_get", lambda *a, **k: resp)
    assert wf.download_limited(object(), "http://x") == (b"abcd", "text/html")


def test_unsafe_url_is_returned_as_error(monkeypatch, tmp_path):
    monkeypatch.setattr(wf, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(wf, "get_web_fetch_provider", lambda mission_id=None: "original")
    tool = wf.WebPageFetcherTool()
    result = asyncio.run(tool.execute("http://169.254.169.254/latest/meta-data"))
    assert result.get("error_type") == "blocked_url"
    assert list(tmp_path.iterdir()) == []  # nothing cached


# --- arXiv ----------------------------------------------------------------------------------

@pytest.mark.parametrize("url,expected", [
    ("https://arxiv.org/abs/2312.12345v2", "2312.12345"),
    ("https://arxiv.org/abs/solv-int/9901001v1", "solv-int/9901001"),
    ("https://arxiv.org/pdf/hep-th/9901001", "hep-th/9901001"),
    ("https://arxiv.org/abs/cs.AI/0301234v3", "cs.AI/0301234"),
])
def test_arxiv_id_normalization(url, expected):
    assert ax.ArXivFetcherTool.is_arxiv_url(url) == (True, expected)


def test_arxiv_throttle_spaces_requests(monkeypatch):
    sleeps = []

    async def fake_sleep(d):
        sleeps.append(d)
    monkeypatch.setattr(ax.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(ax, "_arxiv_next_slot", 0.0)
    monkeypatch.setattr(ax, "ARXIV_MIN_REQUEST_INTERVAL", 3.0)

    async def go():
        for _ in range(3):
            await ax._arxiv_throttle()
    asyncio.run(go())
    assert len(sleeps) == 2 and all(2.5 < d <= 3.0 for d in sleeps[:1])


# --- web search -----------------------------------------------------------------------------

class _StatusError(Exception):
    def __init__(self, status, msg="x"):
        super().__init__(msg)
        self.status = status


def test_classify_uses_status_not_message_text():
    assert ws.classify_search_error(_StatusError(401)) == "auth"
    assert ws.classify_search_error(_StatusError(429)) == "quota"
    # Message words that used to trigger the substring matches
    assert ws.classify_search_error(ValueError("rate limit of results per page is 401 chars")) == "other"
    assert ws.classify_search_error(ConnectionError("down")) == "network"


def test_call_with_retries(monkeypatch):
    async def fake_sleep(_):
        return None
    monkeypatch.setattr(ws.asyncio, "sleep", fake_sleep)
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise _StatusError(503)
        return "ok"
    assert asyncio.run(ws.call_with_retries(flaky)) == "ok" and calls["n"] == 3

    async def unauthorized():
        calls["n"] += 1
        raise _StatusError(401)
    calls["n"] = 0
    with pytest.raises(_StatusError):
        asyncio.run(ws.call_with_retries(unauthorized))
    assert calls["n"] == 1
