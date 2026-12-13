from fastapi import Depends, HTTPException, WebSocket, status, Request, Header
from fastapi.security import HTTPBearer
from sqlalchemy.orm import Session
from typing import Annotated, Optional
from urllib.parse import urlparse
import hmac
import logging
import os

from database import crud, models
from database.database import get_db
from auth import security

logger = logging.getLogger(__name__)

security_scheme = HTTPBearer(auto_error=False)

CSRF_PROTECTED_METHODS = {"POST", "PUT", "DELETE", "PATCH"}


def _bearer_token(request) -> Optional[str]:
    auth_header = request.headers.get("authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header.split(" ", 1)[1].strip() or None
    return None


def csrf_check_required(method: str, authenticated_via_header: bool) -> bool:
    """
    CSRF only matters when the browser attaches credentials on its own, i.e. the cookie.
    A request authenticated by an ``Authorization: Bearer`` header cannot be forged
    cross-site (another origin cannot set that header), so it is exempt.
    """
    return method.upper() in CSRF_PROTECTED_METHODS and not authenticated_via_header


def get_current_user_from_cookie(request: Request, db: Session = Depends(get_db)):
    """
    Extract user from JWT token sent in the Authorization header or the HttpOnly cookie.

    State-changing requests (POST/PUT/PATCH/DELETE) authenticated by the cookie must carry
    a matching X-CSRF-Token header (double submit cookie); header-authenticated requests are exempt.
    """
    header_token = _bearer_token(request)
    cookie_token = request.cookies.get("access_token")

    if not header_token and not cookie_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    username = None
    authenticated_via_header = False
    if header_token:
        username = security.verify_token(header_token)
        authenticated_via_header = username is not None
    if username is None and cookie_token:
        username = security.verify_token(cookie_token)
    if username is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if csrf_check_required(request.method, authenticated_via_header):
        verify_csrf_token(request)

    user = crud.get_user_by_username(db, username=username)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="This account has been disabled",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user

def verify_csrf_token(request: Request):
    """
    Verify CSRF token using double submit cookie pattern by reading header directly.
    """
    if request.method in CSRF_PROTECTED_METHODS:
        x_csrf_token = request.headers.get("x-csrf-token")
        cookie_csrf_token = request.cookies.get("csrf_token")

        if not cookie_csrf_token or not x_csrf_token:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF token missing"
            )
        
        if not hmac.compare_digest(cookie_csrf_token.encode(), x_csrf_token.encode()):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF token mismatch"
            )
            
    return True

def get_current_user_with_csrf(
    request: Request,
    db: Session = Depends(get_db),
    csrf_verified: bool = Depends(verify_csrf_token)
):
    """
    Get current user with CSRF protection for state-changing operations
    """
    return get_current_user_from_cookie(request, db)

def get_current_user_optional(request: Request, db: Session = Depends(get_db)):
    """
    Get current user if authenticated, otherwise return None
    """
    try:
        return get_current_user_from_cookie(request, db)
    except HTTPException:
        return None

def get_current_admin_user(current_user: models.User = Depends(get_current_user_from_cookie)):
    """
    Get current user and check if they are an admin.
    """
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The user doesn't have enough privileges"
        )
    return current_user

async def get_current_user_from_cookie_ws(websocket: "WebSocket", db: Session):
    """
    Extract user from JWT token stored in HttpOnly cookie for WebSocket connections
    """
    try:
        # Get token from cookie (only honoured for trusted origins, see get_websocket_token)
        token = get_websocket_token(websocket)
        
        if not token:
            return None
        
        username = security.verify_token(token)
        if username is None:
            return None
        
        user = crud.get_user_by_username(db, username=username)
        if user is not None and not user.is_active:
            return None
        return user
    except Exception:
        return None


def _configured_origins() -> set:
    origins = os.getenv("CORS_ALLOWED_ORIGINS", "")
    return {o.strip().rstrip("/").lower() for o in origins.split(",") if o.strip() and o.strip() != "*"}


def websocket_origin_allowed(websocket) -> bool:
    """
    Cross-site WebSocket hijacking guard for cookie-authenticated handshakes.

    Browsers attach cookies to WebSocket handshakes from any page and WebSockets are not
    covered by CORS, so the Origin must be checked. Allowed: no Origin header (non-browser
    clients), an Origin whose hostname matches the Host / X-Forwarded-Host the request
    arrived on (same site, any port, e.g. nginx on :3030), or an origin listed in
    CORS_ALLOWED_ORIGINS.
    """
    origin = websocket.headers.get("origin")
    if not origin:
        return True
    if origin.rstrip("/").lower() in _configured_origins():
        return True
    origin_host = (urlparse(origin).hostname or "").lower()
    for header in ("x-forwarded-host", "host"):
        value = websocket.headers.get(header)
        if not value:
            continue
        request_host = (urlparse("//" + value.split(",")[0].strip()).hostname or "").lower()
        if origin_host and origin_host == request_host:
            return True
    return False


def get_websocket_token(websocket) -> Optional[str]:
    """
    JWT for a WebSocket handshake: the ``?token=`` query parameter if present, otherwise
    the HttpOnly ``access_token`` cookie when the Origin is trusted.
    """
    token = websocket.query_params.get("token")
    if token:
        return token
    token = websocket.cookies.get("access_token")
    if token and websocket_origin_allowed(websocket):
        return token
    if token:
        logger.warning("Rejected cookie-authenticated WebSocket from untrusted origin %s",
                       websocket.headers.get("origin"))
    return None


def user_owns_mission(db: Session, mission_id: str, user_id: int) -> bool:
    """True if the mission exists and belongs (via its chat) to ``user_id``."""
    if not mission_id:
        return False
    try:
        return crud.get_mission(db, mission_id=mission_id, user_id=user_id) is not None
    except Exception:
        # Malformed ids (e.g. not a UUID) are treated as "not found"
        db.rollback()
        return False


def ensure_mission_owned(db: Session, mission_id: str, user) -> str:
    """Raise 404 unless ``user`` owns ``mission_id``. Missing and not-yours look the same."""
    if not user_owns_mission(db, mission_id, user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mission not found")
    return mission_id


def get_owned_mission_id(
    mission_id: str,
    current_user: models.User = Depends(get_current_user_from_cookie),
    db: Session = Depends(get_db),
) -> str:
    """
    Path dependency for ``/missions/{mission_id}/...`` routes: authenticates the user and
    verifies they own the mission. Routes use it through the ``OwnedMissionId`` alias below.
    """
    return ensure_mission_owned(db, mission_id, current_user)


# Annotated alias so routes can write ``mission_id: OwnedMissionId`` regardless of parameter order.
OwnedMissionId = Annotated[str, Depends(get_owned_mission_id)]
