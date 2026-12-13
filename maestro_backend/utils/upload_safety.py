"""
Helpers for handling uploaded files safely.

* ``sanitize_upload_filename`` - the client controls ``UploadFile.filename``; it is used to build
  the on-disk path, so path components and control characters must be removed.
* ``enforce_upload_size`` - reject uploads larger than ``MAX_UPLOAD_SIZE_MB`` (default 200)
  with HTTP 413 before the handler reads them into memory.
"""

import os
import re
import unicodedata

from fastapi import HTTPException

DEFAULT_MAX_UPLOAD_SIZE_MB = 200
_MAX_FILENAME_LENGTH = 200
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def sanitize_upload_filename(filename, default: str = "upload") -> str:
    """Return a safe basename for ``filename`` (no directories, no control characters)."""
    name = unicodedata.normalize("NFC", filename or "")
    # Take the last path component for both POSIX and Windows separators
    name = re.split(r"[\\/]", name)[-1]
    name = _CONTROL_CHARS.sub("", name).strip()
    # Leading dots would create hidden files or "." / ".." entries
    name = name.lstrip(".").strip()
    if not name:
        return default
    if len(name) > _MAX_FILENAME_LENGTH:
        stem, ext = os.path.splitext(name)
        ext = ext[:20]
        name = stem[: _MAX_FILENAME_LENGTH - len(ext)] + ext
    return name


def max_upload_bytes() -> int:
    try:
        mb = float(os.getenv("MAX_UPLOAD_SIZE_MB", DEFAULT_MAX_UPLOAD_SIZE_MB))
    except ValueError:
        mb = DEFAULT_MAX_UPLOAD_SIZE_MB
    return int(mb * 1024 * 1024)


def _upload_size(upload_file):
    size = getattr(upload_file, "size", None)
    if size is not None:
        return size
    f = getattr(upload_file, "file", None)
    if f is None or not hasattr(f, "seek"):
        return None
    position = f.tell()
    f.seek(0, os.SEEK_END)
    size = f.tell()
    f.seek(position)
    return size


def enforce_upload_size(upload_file) -> None:
    """Raise HTTP 413 if the upload is larger than MAX_UPLOAD_SIZE_MB."""
    limit = max_upload_bytes()
    size = _upload_size(upload_file)
    if size is not None and size > limit:
        raise HTTPException(
            status_code=413,
            detail=f"File is too large ({size / (1024 * 1024):.1f} MB). "
                   f"The maximum upload size is {limit // (1024 * 1024)} MB.",
        )


def prepare_upload(upload_file) -> None:
    """Sanitize the filename in place and enforce the size limit."""
    upload_file.filename = sanitize_upload_filename(upload_file.filename)
    enforce_upload_size(upload_file)
