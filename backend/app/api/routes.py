from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.models import Product, Sale, Tenant, User
from app.schemas.schemas import (
    ProductCreate,
    ProductRead,
    ProductRestock,
    SaleCreate,
    SaleRead,
)
from app.services.sms import send_low_stock_sms

router = APIRouter()


@router.post("/products", response_model=ProductRead, status_code=status.HTTP_201_CREATED)
async def create_product(
    payload: ProductCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    shop_id = current_user.shop_id
    try:
        product = Product(
            shop_id=shop_id,
            sku=payload.sku,
            name=payload.name,
            unit_price=payload.unit_price,
            quantity_in_stock=payload.quantity_in_stock,
            reorder_threshold=payload.reorder_threshold,
        )
        db.add(product)
        await db.commit()
        await db.refresh(product)
        return product
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Product violates a database constraint (such as duplicate SKU in this shop).",
        )
    except HTTPException:
        await db.rollback()
        raise
    except Exception:
        await db.rollback()
        raise


@router.get("/products", response_model=list[ProductRead])
async def list_products(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    shop_id = current_user.shop_id
    stmt = (
        select(Product)
        .where(Product.shop_id == shop_id)
        .order_by(Product.created_at.desc())
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.post("/products/{product_id}/restock", response_model=ProductRead)
async def restock_product(
    product_id: UUID,
    payload: ProductRestock,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    shop_id = current_user.shop_id
    try:
        stmt = (
            select(Product)
            .where(Product.id == product_id, Product.shop_id == shop_id)
            .with_for_update()
        )
        product = (await db.execute(stmt)).scalar_one_or_none()
        if not product:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Product not found in your shop",
            )

        product.quantity_in_stock += payload.quantity_added
        await db.commit()
        await db.refresh(product)
        return product
    except HTTPException:
        await db.rollback()
        raise
    except Exception:
        await db.rollback()
        raise


@router.post("/sales", response_model=SaleRead, status_code=status.HTTP_201_CREATED)
async def create_sale(
    payload: SaleCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    shop_id = current_user.shop_id
    should_alert = False
    alert_product_name = ""
    alert_sku = ""
    alert_stock = 0
    alert_threshold = 0

    try:
        stmt = (
            select(Product)
            .where(Product.id == payload.product_id, Product.shop_id == shop_id)
            .with_for_update()
        )
        product = (await db.execute(stmt)).scalar_one_or_none()
        if not product:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Product not found in your shop",
            )

        if product.quantity_in_stock < payload.quantity_sold:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Insufficient stock: only {product.quantity_in_stock} left",
            )

        previous_stock = product.quantity_in_stock
        product.quantity_in_stock -= payload.quantity_sold
        total_amount = Decimal(payload.quantity_sold) * Decimal(str(product.unit_price)
        )
        sale = Sale(
            shop_id=shop_id,
            product_id=product.id,
            recorded_by_user_id=current_user.id,
            quantity_sold=payload.quantity_sold,
            unit_price=product.unit_price,
            total_amount=total_amount,
        )
        db.add(sale)

        if (
            previous_stock > product.reorder_threshold
            and product.quantity_in_stock <= product.reorder_threshold
        ):
            should_alert = True
            alert_product_name = product.name
            alert_sku = product.sku
            alert_stock = product.quantity_in_stock
            alert_threshold = product.reorder_threshold

        await db.commit()
        await db.refresh(sale)
        if should_alert:
            tenant = (
                await db.execute(select(Tenant).where(Tenant.id == shop_id))
            ).scalar_one_or_none()
            background_tasks.add_task(
                send_low_stock_sms,
                shop_id=str(shop_id),
                phone=tenant.phone if tenant else None,
                product_name=alert_product_name,
                sku=alert_sku,
                remaining_stock=alert_stock,
                reorder_threshold=alert_threshold,
            )

        sale.remaining_stock = product.quantity_in_stock
        sale.low_stock_alert_triggered = should_alert
        return sale
    except HTTPException:
        await db.rollback()
        raise
    except Exception:
        await db.rollback()
        raise