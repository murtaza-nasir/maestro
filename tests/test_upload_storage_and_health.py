"""
Streamed upload storage and the liveness/readiness endpoints.

Run with:  PYTHONPATH=maestro_backend python -m pytest tests/test_upload_storage_and_health.py
"""
import hashlib
import io
import os

import pytest

from services.upload_storage import UploadTooLargeError, discard_temp_upload, stream_upload_to_temp


def test_stream_upload_hashes_and_copies_in_chunks(tmp_path):
    payload = os.urandom(3 * 1024 + 17)
    digest, size, temp_path = stream_upload_to_temp(io.BytesIO(payload), str(tmp_path), chunk_size=1024)
    assert digest == hashlib.sha256(payload).hexdigest()
    assert size == len(payload)
    assert os.path.dirname(temp_path) == str(tmp_path)
    with open(temp_path, "rb") as f:
        assert f.read() == payload
    discard_temp_upload(temp_path)
    assert not os.path.exists(temp_path)
    discard_temp_upload(temp_path)  # idempotent


def test_stream_upload_enforces_limit_and_cleans_up(tmp_path):
    with pytest.raises(UploadTooLargeError):
        stream_upload_to_temp(io.BytesIO(b"x" * 5000), str(tmp_path), max_bytes=4096, chunk_size=1024)
    assert list(tmp_path.iterdir()) == []


@pytest.fixture
def client(monkeypatch):
    from tests.runtime_stubs import install_heavy_dependency_stubs
    install_heavy_dependency_stubs()
    import main
    from fastapi.testclient import TestClient
    # No context manager: startup handlers (database init, recovery) are not run
    return main, TestClient(main.app)


def test_health_is_liveness_and_ready_checks_database(client, monkeypatch):
    main, http = client
    monkeypatch.setattr(main, "test_connection", lambda: False)
    assert http.get("/health").status_code == 200
    assert http.get("/ready").status_code == 503
    assert http.get("/health", params={"deep": "true"}).status_code == 503
    monkeypatch.setattr(main, "test_connection", lambda: True)
    assert http.get("/ready").json() == {"status": "healthy", "database": "ok"}
