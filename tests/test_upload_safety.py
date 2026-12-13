"""Tests for maestro_backend/utils/upload_safety.py (run with maestro_backend on PYTHONPATH)."""
import io
import types

import pytest
from fastapi import HTTPException

from utils.upload_safety import enforce_upload_size, prepare_upload, sanitize_upload_filename


@pytest.mark.parametrize("raw,expected", [
    ("paper.pdf", "paper.pdf"),
    ("../../etc/cron.d/evil.pdf", "evil.pdf"),
    ("..\\..\\windows\\evil.docx", "evil.docx"),
    ("/abs/path/report.md", "report.md"),
    ("na\x00me\r\n.pdf", "name.pdf"),
    ("..", "upload"),
    ("", "upload"),
    (None, "upload"),
    (".hidden.pdf", "hidden.pdf"),
    ("Résumé 2024.pdf", "Résumé 2024.pdf"),
])
def test_sanitize_upload_filename(raw, expected):
    assert sanitize_upload_filename(raw) == expected


def test_long_filename_keeps_extension():
    name = sanitize_upload_filename("a" * 500 + ".pdf")
    assert len(name) == 200 and name.endswith(".pdf")


def test_upload_size_limit(monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_SIZE_MB", "1")
    small = types.SimpleNamespace(filename="ok.pdf", size=1024, file=None)
    enforce_upload_size(small)
    big = types.SimpleNamespace(filename="big.pdf", size=2 * 1024 * 1024, file=None)
    with pytest.raises(HTTPException) as exc:
        enforce_upload_size(big)
    assert exc.value.status_code == 413
    # No .size attribute: measured from the spooled file without moving the read position
    f = io.BytesIO(b"x" * (2 * 1024 * 1024))
    unknown = types.SimpleNamespace(filename="big.pdf", size=None, file=f)
    with pytest.raises(HTTPException):
        enforce_upload_size(unknown)
    assert f.tell() == 0


def test_prepare_upload_sanitizes_in_place(monkeypatch):
    monkeypatch.delenv("MAX_UPLOAD_SIZE_MB", raising=False)
    upload = types.SimpleNamespace(filename="../x/../../y.pdf", size=10, file=None)
    prepare_upload(upload)
    assert upload.filename == "y.pdf"
