import jwt
from datetime import datetime, timedelta, timezone
from fastapi import Header, HTTPException
from src.db import get_tenant_settings, get_tenant_secret

ALGORITHM = "HS256"
EXPIRE_HOURS = 24


async def create_token(user_id: str) -> str:
    settings = await get_tenant_settings()
    secret = get_tenant_secret(settings, "jwt_secret_ssm")
    payload = {
        "sub": user_id,
        "exp": datetime.now(timezone.utc) + timedelta(hours=EXPIRE_HOURS),
    }
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


async def decode_token(token: str) -> str:
    """Returns user_id or raises HTTPException."""
    settings = await get_tenant_settings()
    secret = get_tenant_secret(settings, "jwt_secret_ssm")
    try:
        payload = jwt.decode(token, secret, algorithms=[ALGORITHM])
        return payload["sub"]
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")


async def require_user(authorization: str = Header(...)) -> str:
    """FastAPI dependency — extracts user_id from Bearer token."""
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    return await decode_token(authorization[7:])
