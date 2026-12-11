from app.services.sms import send_low_stock_sms
import logging
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user  # adjust to your actual auth dependency
from app.core.database import get_db
from app.models import Product, Sale, Tenant, User  # adjust model names/paths if needed

logger = logging.getLogger("sms_alerts")
router = APIRouter(tags=["sales"])


class SaleCreate(BaseModel):
    product_id: UUID
    quantity_sold: int = Field(gt=0)


class SaleResponse(BaseModel):
    id: UUID
    shop_id: UUID
    product_id: UUID
    quantity_sold: int
    total_amount: Decimal
    remaining_stock: int
    low_stock_alert_triggered: bool

    model_config = {"from_attributes": True}


@router.post("/", response_model=SaleResponse, status_code=status.HTTP_201_CREATED)
async def create_sale(
    payload: SaleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        stmt = (
            select(Product)
            .where(
                Product.id == payload.product_id,
                Product.shop_id == current_user.shop_id,
            )
            .with_for_update()
        )
        result = await db.execute(stmt)
        product = result.scalar_one_or_none()

        if product is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Product not found for this shop",
            )

        if product.quantity_in_stock < payload.quantity_sold:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Insufficient stock for this sale",
            )

        previous_stock = product.quantity_in_stock
        product.quantity_in_stock -= payload.quantity_sold
        total_amount = Decimal(str(product.unit_price)) * payload.quantity_sold

        sale = Sale(
            shop_id=current_user.shop_id,
            product_id=product.id,
            quantity_sold=payload.quantity_sold,
            total_amount=total_amount,
        )
        db.add(sale)
        await db.commit()
        await db.refresh(sale)
        await db.refresh(product)
        crossed_downward = (
            previous_stock > product.reorder_threshold
            and product.quantity_in_stock <= product.reorder_threshold
        )
        if crossed_downward:
            _tenant_res = await db.execute(select(Tenant).where(Tenant.id == current_user.shop_id))
            _tenant = _tenant_res.scalar_one_or_none()
            await send_low_stock_sms(
                shop_id=current_user.shop_id,
                phone=_tenant.phone if _tenant else None,
                sku=product.sku,
                product_name=product.name,
                remaining_stock=product.quantity_in_stock,
                reorder_threshold=product.reorder_threshold,
            )

        low_stock_triggered = crossed_downward
        if low_stock_triggered:
            tenant_res = await db.execute(
                select(Tenant).where(Tenant.id == current_user.shop_id)
            )
            tenant = tenant_res.scalar_one_or_none()
            phone = tenant.phone if tenant and tenant.phone else "N/A"
            logger.warning(
                "SMS_ALERT -> shop=%s phone=%s sku=%s name=%s stock=%s threshold=%s",
                current_user.shop_id,
                phone,
                product.sku,
                product.name,
                product.quantity_in_stock,
                product.reorder_threshold,
            )

        return SaleResponse(
            id=sale.id,
            shop_id=sale.shop_id,
            product_id=sale.product_id,
            quantity_sold=sale.quantity_sold,
            total_amount=sale.total_amount,
            remaining_stock=product.quantity_in_stock,
            low_stock_alert_triggered=low_stock_triggered,
        )
    except HTTPException:
        await db.rollback()
        raise
    except Exception:
        await db.rollback()
        raise