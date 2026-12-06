from uuid import UUID
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.security import decode_access_token
from app.models import Tenant, User

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = decode_access_token(credentials.credentials)
        user_id_raw = payload.get("sub")
        shop_id_raw = payload.get("shop_id")
        if not user_id_raw or not shop_id_raw:
            raise ValueError("Missing token claims")
        user_id = UUID(user_id_raw)
        shop_id = UUID(shop_id_raw)
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    stmt = (
        select(User)
        .join(Tenant, Tenant.id == User.shop_id)
        .where(
            User.id == user_id,
            User.shop_id == shop_id,
            User.is_active.is_(True),
            Tenant.is_active.is_(True),
        )
    )
    user = (await db.execute(stmt)).scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User or shop is inactive or not found",
        )

    return user


def get_current_shop_id(current_user: User = Depends(get_current_user)) -> UUID:
    return current_user.shop_id