from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.models import Actor


bearer = HTTPBearer(auto_error=False)


def create_token(actor_id: str, role: str) -> str:
    payload = {
        "sub": actor_id,
        "role": role,
        "exp": datetime.now(timezone.utc) + timedelta(days=2),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


async def current_actor(
    creds: HTTPAuthorizationCredentials = Depends(bearer),
    db: AsyncSession = Depends(get_db),
) -> Actor:
    if not creds:
        raise HTTPException(
            401, detail={"error": "unauthorized", "message": "Bearer token required"}
        )
    try:
        data = jwt.decode(creds.credentials, settings.jwt_secret, algorithms=["HS256"])
    except JWTError:
        raise HTTPException(
            401, detail={"error": "unauthorized", "message": "Invalid token"}
        )

    actor_id = data.get("sub")
    token_role = data.get("role")
    actor = await db.get(Actor, actor_id) if actor_id else None
    if not actor or not actor.active:
        raise HTTPException(
            401, detail={"error": "unauthorized", "message": "Actor unavailable"}
        )
    if token_role != actor.role:
        raise HTTPException(
            401, detail={"error": "unauthorized", "message": "Token role mismatch"}
        )
    return actor


def require(*roles: str):
    async def check(actor: Actor = Depends(current_actor)) -> Actor:
        if actor.role not in roles:
            raise HTTPException(
                403, detail={"error": "forbidden", "message": "Insufficient role"}
            )
        return actor

    return check
