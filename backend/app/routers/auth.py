from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.security import CurrentUser, create_access_token, get_current_user, verify_password

router = APIRouter(prefix="/auth", tags=["Authentication"])

class LoginRequest(BaseModel):
    email: EmailStr
    password: str


cat << 'EOF' > backend/app/routers/auth.py
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.security import CurrentUser, create_access_token, get_current_user, verify_password

router = APIRouter(prefix="/auth", tags=["Authentication"])

class LoginRequest(BaseModel):
    email: EmailStr
    password: str

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    shop_id: str
    full_name: str

@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        text("""
            SELECT id, shop_id, full_name, email, password_hash, role, is_active
            FROM users
            WHERE LOWER(email) = LOWER(:email)
        """),
        {"email": payload.email},
    )
    user = result.first()
    if not user or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    token = create_access_token(
        user_id=user.id,
        shop_id=user.shop_id,
        email=user.email,
        role=user.role,
    )
    return TokenResponse(
        access_token=token,
        role=user.role,
        shop_id=str(user.shop_id),
        full_name=user.full_name,
    )

@router.get("/me")
async def me(current_user: CurrentUser = Depends(get_current_user)):
    return current_user
