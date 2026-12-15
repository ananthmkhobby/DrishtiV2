"""Password hashing and JWT issuing. Verification lives in app/dependencies.py."""
import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
from jose import jwt

from app.config import get_settings

# Unambiguous alphabet (no 0/O/1/I/L) for codes a child types on a tablet.
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
LINK_CODE_LEN = 8
LINK_CODE_TTL = timedelta(minutes=15)
STATION_TOKEN_TTL = timedelta(hours=12)
DEVICE_TOKEN_TTL = timedelta(days=180)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str | None) -> bool:
    # Always run a bcrypt compare so a missing user/hash costs the same time.
    h = (password_hash or _DUMMY_HASH).encode()
    ok = bcrypt.checkpw(password.encode()[:72], h)
    return ok and password_hash is not None


_DUMMY_HASH = bcrypt.hashpw(b"dummy", bcrypt.gensalt()).decode()


def _encode(claims: dict, ttl: timedelta) -> str:
    s = get_settings()
    now = datetime.now(timezone.utc)
    return jwt.encode({**claims, "iat": now, "exp": now + ttl}, s.jwt_secret_key, algorithm=s.jwt_algorithm)


def create_guardian_token(guardian_id: uuid.UUID) -> str:
    return _encode({"sub": str(guardian_id), "role": "guardian"}, timedelta(minutes=get_settings().jwt_expiry_minutes))


def create_device_token(parent_id: uuid.UUID, device_id: uuid.UUID | None = None) -> str:
    """A family tablet: can list its family's children and start their homework, nothing else. With a device id it can be cut off by itself."""
    claims = {"sub": str(parent_id), "role": "device"}
    if device_id is not None:
        claims["did"] = str(device_id)
    return _encode(claims, DEVICE_TOKEN_TTL)


def create_station_token(station_id: uuid.UUID, session_id: uuid.UUID) -> str:
    return _encode({"sub": str(station_id), "role": "station", "sid": str(session_id)}, STATION_TOKEN_TTL)


def new_link_code() -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(LINK_CODE_LEN))


def hash_link_code(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


create_teacher_token = create_guardian_token  # older tests and scripts still use this name
