import os
import jwt
from datetime import datetime, timedelta, timezone
from fastapi import Header, HTTPException

SECRET = os.getenv("JWT_SECRET", "conjure-dev-secret-change-me")
ALGORITHM = "HS256"
EXPIRE_HOURS = 24


def create_token(user_id: str) -> str:
    payload = {
        "sub": user_id,
        "exp": datetime.now(timezone.utc) + timedelta(hours=EXPIRE_HOURS),
    }
    return jwt.encode(payload, SECRET, algorithm=ALGORITHM)


def decode_token(token: str) -> str:
    """Returns user_id or raises HTTPException."""
    try:
        payload = jwt.decode(token, SECRET, algorithms=[ALGORITHM])
        return payload["sub"]
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")


async def require_user(authorization: str = Header(...)) -> str:
    """FastAPI dependency — extracts user_id from Bearer token."""
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    return decode_token(authorization[7:])
