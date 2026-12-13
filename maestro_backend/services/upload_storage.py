"""
Helpers for storing uploaded files without reading them into memory.

The upload endpoints used to call `await file.read()`, which loads the whole
upload into memory and then hashes and writes it on the event loop.
stream_upload_to_temp() copies the (already spooled) upload to a temporary
file in the destination directory in fixed-size chunks while computing its
SHA-256, so memory use is bounded and the work can run in a worker thread.
The caller renames the temporary file into place (same filesystem, atomic)
or deletes it, e.g. when the upload turns out to be a duplicate.
"""
import hashlib
import os
import uuid
from typing import BinaryIO, Optional, Tuple

UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1 MiB


class UploadTooLargeError(ValueError):
    """Raised when an upload exceeds the max_bytes limit passed to stream_upload_to_temp."""


def stream_upload_to_temp(
    source: BinaryIO,
    upload_dir: str,
    max_bytes: Optional[int] = None,
    chunk_size: int = UPLOAD_CHUNK_SIZE,
) -> Tuple[str, int, str]:
    """
    Copy `source` to a temporary file in `upload_dir`, hashing as it goes.

    Returns (sha256_hex, size_in_bytes, temp_path). If `max_bytes` is set and
    the upload is larger, the temporary file is removed and UploadTooLargeError
    is raised. Synchronous: call it via run_in_threadpool from async code.
    """
    os.makedirs(upload_dir, exist_ok=True)
    temp_path = os.path.join(upload_dir, f".upload-{uuid.uuid4().hex}.part")
    hasher = hashlib.sha256()
    size = 0
    try:
        source.seek(0)
        with open(temp_path, "wb") as out:
            while True:
                chunk = source.read(chunk_size)
                if not chunk:
                    break
                size += len(chunk)
                if max_bytes is not None and size > max_bytes:
                    raise UploadTooLargeError(f"Upload exceeds the {max_bytes} byte limit")
                hasher.update(chunk)
                out.write(chunk)
    except BaseException:
        discard_temp_upload(temp_path)
        raise
    return hasher.hexdigest(), size, temp_path


def discard_temp_upload(temp_path: Optional[str]) -> None:
    """Remove a temporary upload file if it still exists."""
    if temp_path:
        try:
            os.remove(temp_path)
        except FileNotFoundError:
            pass
