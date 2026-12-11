from datetime import datetime
from decimal import Decimal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, EmailStr, Field


class ORMBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Tenants ---
class TenantCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    phone: str | None = Field(default=None, max_length=30)


class TenantRead(ORMBase):
    id: UUID
    name: str
    phone: str | None
    is_active: bool
    created_at: datetime


# --- Users ---
class UserCreate(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=150)
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)
    role: str = Field(default="staff", max_length=50)


class UserRead(ORMBase):
    id: UUID
    shop_id: UUID
    full_name: str
    email: str
    role: str
    is_active: bool
    created_at: datetime


# --- Products ---
class ProductCreate(BaseModel):
    sku: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=200)
    unit_price: Decimal = Field(..., gt=0, decimal_places=2)
    quantity_in_stock: int = Field(default=0, ge=0)
    reorder_threshold: int = Field(default=5, ge=0)


class ProductUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    unit_price: Decimal | None = Field(default=None, ge=0, decimal_places=2)
    quantity_in_stock: int | None = Field(default=None, ge=0)
    reorder_threshold: int | None = Field(default=None, ge=0)
class ProductRestock(BaseModel):
    quantity_added: int = Field(..., gt=0)

class ProductRead(ORMBase):
    id: UUID
    shop_id: UUID
    sku: str
    name: str
    unit_price: Decimal
    quantity_in_stock: int
    reorder_threshold: int
    created_at: datetime


# --- Sales ---
class SaleCreate(BaseModel):
    product_id: UUID
    quantity_sold: int = Field(..., gt=0)


class SaleRead(ORMBase):
    id: UUID
    shop_id: UUID
    product_id: UUID
    recorded_by_user_id: UUID | None
    quantity_sold: int
    unit_price: Decimal
    total_amount: Decimal
    created_at: datetime
    remaining_stock: int = 0
    low_stock_alert_triggered: bool = False
