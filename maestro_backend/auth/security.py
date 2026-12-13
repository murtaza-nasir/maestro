from passlib.context import CryptContext
from jose import JWTError, jwt
from datetime import datetime, timedelta
import os
import secrets

# Placeholder values that ship in templates/compose files. A JWT signed with any of these
# can be forged by anyone who has read the repository, so they are refused at startup.
KNOWN_PLACEHOLDER_SECRETS = {
    "a_very_secret_key",
    "your-secret-key-change-this",
    "your-secret-key-here-change-in-production",
    "GENERATE_A_RANDOM_KEY_DO_NOT_USE_DEFAULT",
}
MIN_SECRET_KEY_LENGTH = 32

# Default admin passwords from templates. Not fatal (the admin can change it after login),
# but logged loudly wherever we can see it.
KNOWN_DEFAULT_ADMIN_PASSWORDS = {"admin123", "admin", "password", "CHANGE_THIS_ADMIN_PASSWORD"}


class InsecureSecretKeyError(RuntimeError):
    """Raised when JWT_SECRET_KEY is missing or is a known/weak placeholder."""


def secret_key_problem(key):
    """Return a short description of what is wrong with ``key``, or None if it is acceptable."""
    if not key:
        return "JWT_SECRET_KEY is not set"
    if key in KNOWN_PLACEHOLDER_SECRETS or key.startswith("CHANGE_THIS"):
        return "JWT_SECRET_KEY is still set to a placeholder value from the example configuration"
    if len(key) < MIN_SECRET_KEY_LENGTH:
        return f"JWT_SECRET_KEY is too short ({len(key)} characters, need at least {MIN_SECRET_KEY_LENGTH})"
    return None


def is_default_admin_password(password):
    return password in KNOWN_DEFAULT_ADMIN_PASSWORDS or (password or "").startswith("CHANGE_THIS")


MIN_PASSWORD_LENGTH = 8


def password_problem(password):
    """Return why a new password is not acceptable, or None."""
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters long"
    return None


# Try JWT_SECRET_KEY first (new standard), fall back to SECRET_KEY for compatibility.
# No insecure fallback: ensure_secret_key_configured() refuses to start the API without a real key.
# (This module is also imported by the doc-processor and CLI tools, which never sign tokens,
# so the check is not done at import time.)
SECRET_KEY = os.getenv("JWT_SECRET_KEY") or os.getenv("SECRET_KEY")


def ensure_secret_key_configured():
    """Raise InsecureSecretKeyError with setup instructions if SECRET_KEY is unsafe."""
    problem = secret_key_problem(SECRET_KEY)
    if problem:
        raise InsecureSecretKeyError(
            f"{problem}. Refusing to start: anyone could forge login tokens. "
            "Run ./setup-env.sh (or setup-env.ps1) to generate a .env file, or set "
            "JWT_SECRET_KEY to a random value of at least 32 characters, e.g. the output of "
            "`openssl rand -hex 32`."
        )
    return SECRET_KEY


ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30
REMEMBER_ME_TOKEN_EXPIRE_DAYS = 30  # 30 days for remember me tokens

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def verify_password(plain_password, hashed_password):
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password):
    return pwd_context.hash(password)

def create_access_token(data: dict, expires_delta: timedelta | None = None):
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=15)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, ensure_secret_key_configured(), algorithm=ALGORITHM)
    return encoded_jwt

def create_csrf_token():
    """Generate a secure random CSRF token"""
    return secrets.token_urlsafe(32)

def verify_token(token: str):
    """Verify and decode JWT token"""
    try:
        payload = jwt.decode(token, ensure_secret_key_configured(), algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            return None
        return username
    except JWTError:
        return None
