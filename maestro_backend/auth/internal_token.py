"""
Shared secret for service-to-service calls (doc-processor -> backend ``/api/internal/*``).

Resolution order:

1. ``INTERNAL_API_TOKEN`` environment variable, if set (recommended when the services run on
   different hosts).
2. Otherwise a random token stored in a file both containers can read. The default path is
   ``<maestro_backend>/data/.internal_api_token``, which is ``/app/data`` inside the backend and
   doc-processor containers - the same bind mount (``./maestro_backend/data``) in the stock compose
   files, so existing setups keep working without a new variable. Override with
   ``INTERNAL_API_TOKEN_FILE``. Whichever process starts first creates the file.

(The doc-processor container does not receive JWT_SECRET_KEY in the stock compose files, so the
token cannot simply be derived from it.)
"""

import hmac
import logging
import os
import secrets
import threading
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

INTERNAL_TOKEN_HEADER = "X-Internal-Token"

_DEFAULT_TOKEN_FILE = Path(__file__).resolve().parent.parent / "data" / ".internal_api_token"
_lock = threading.Lock()
_cached_token: Optional[str] = None


def _token_file() -> Path:
    return Path(os.getenv("INTERNAL_API_TOKEN_FILE") or _DEFAULT_TOKEN_FILE)


def _read_token(path: Path) -> Optional[str]:
    try:
        token = path.read_text(encoding="utf-8").strip()
        return token or None
    except FileNotFoundError:
        return None


def _load_or_create_token(path: Path) -> str:
    token = _read_token(path)
    if token:
        return token
    path.parent.mkdir(parents=True, exist_ok=True)
    new_token = secrets.token_urlsafe(32)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(new_token)
        try:
            # Atomic and exclusive: fails if another process created the file first
            os.link(str(tmp), str(path))
            return new_token
        except FileExistsError:
            pass
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    token = _read_token(path)
    if not token:
        raise RuntimeError(f"Internal API token file {path} is empty")
    return token


def get_internal_api_token() -> str:
    """Return the shared internal API token (cached per process)."""
    global _cached_token
    env_token = os.getenv("INTERNAL_API_TOKEN")
    if env_token:
        return env_token
    with _lock:
        if _cached_token:
            return _cached_token
        path = _token_file()
        try:
            _cached_token = _load_or_create_token(path)
        except OSError as e:
            # Unwritable/unreadable location: fall back to a per-process secret. Internal
            # calls from other processes will then be rejected until INTERNAL_API_TOKEN is set.
            logger.warning("Could not read or create internal API token file %s (%s); "
                           "set INTERNAL_API_TOKEN for service-to-service calls.", path, e)
            _cached_token = secrets.token_urlsafe(32)
        return _cached_token


def is_valid_internal_token(candidate: Optional[str]) -> bool:
    if not candidate:
        return False
    return hmac.compare_digest(candidate.encode(), get_internal_api_token().encode())


def internal_auth_headers() -> dict:
    """Headers to attach to outgoing requests to ``/api/internal/*``."""
    return {INTERNAL_TOKEN_HEADER: get_internal_api_token()}
