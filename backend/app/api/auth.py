from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.security import create_access_token, hash_password, verify_password
from app.models import Tenant, User
from app.schemas import TenantCreate, TenantRead, UserCreate, UserRead

router = APIRouter(prefix="/auth", tags=["Auth"])


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class RegisterShopRequest(BaseModel):
    shop: TenantCreate
    owner: UserCreate


class RegisterShopResponse(BaseModel):
    tenant: TenantRead
    user: UserRead
    access_token: str
    token_type: str = "bearer"


@router.post("/register-shop", response_model=RegisterShopResponse, status_code=status.HTTP_201_CREATED)
async def register_shop(
    payload: RegisterShopRequest,
    db: AsyncSession = Depends(get_db),
) -> RegisterShopResponse:
    existing_user = (
        await db.execute(select(User).where(User.email == payload.owner.email))
    ).scalar_one_or_none()
    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists",
        )

    try:
        tenant = Tenant(
            name=payload.shop.name,
            phone=payload.shop.phone,
        )
        db.add(tenant)
        await db.flush()

        user = User(
            shop_id=tenant.id,
            full_name=payload.owner.full_name,
            email=payload.owner.email,
            password_hash=hash_password(payload.owner.password),
            role="owner",
        )
        db.add(user)
        await db.commit()
        await db.refresh(tenant)
        await db.refresh(user)
    except Exception:
        await db.rollback()
        raise
        raise
    token = create_access_token(user_id=user.id, shop_id=tenant.id, role=user.role)
    return RegisterShopResponse(tenant=tenant, user=user, access_token=token)


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    stmt = (
        select(User)
        .join(Tenant, Tenant.id == User.shop_id)
        .where(
            User.email == payload.email,
            User.is_active.is_(True),
            Tenant.is_active.is_(True),
        )
    )
    user = (await db.execute(stmt)).scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    token = create_access_token(user_id=user.id, shop_id=user.shop_id, role=user.role)
    return TokenResponse(access_token=token)