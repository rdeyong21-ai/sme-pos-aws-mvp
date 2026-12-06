from decimal import Decimal
from uuid import UUID
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_current_shop_id, get_current_user
from app.core.database import get_db
from app.models import Product, Sale, Tenant, User
from app.schemas import ProductCreate, ProductRead, SaleCreate, SaleRead
from app.services.sms import send_low_stock_sms

router = APIRouter(tags=["Inventory & Sales"])


@router.post("/products", response_model=ProductRead, status_code=status.HTTP_201_CREATED)
async def create_product(
    payload: ProductCreate,
    shop_id: UUID = Depends(get_current_shop_id),
    db: AsyncSession = Depends(get_db),
) -> Product:
    existing_stmt = select(Product).where(
        Product.shop_id == shop_id,
        Product.sku == payload.sku,
    )
    if (await db.execute(existing_stmt)).scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A product with this SKU already exists in your shop",
        )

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


@router.get("/products", response_model=list[ProductRead])
async def list_products(
    shop_id: UUID = Depends(get_current_shop_id),
    db: AsyncSession = Depends(get_db),
) -> list[Product]:
    stmt = (
        select(Product)
        .where(Product.shop_id == shop_id)
        .order_by(Product.created_at.desc())
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


@router.post("/sales", response_model=SaleRead, status_code=status.HTTP_201_CREATED)
async def record_sale(
    payload: SaleCreate,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    shop_id: UUID = Depends(get_current_shop_id),
    db: AsyncSession = Depends(get_db),
) -> Sale:
    async with db.begin():
        # Lock the product row within this shop so concurrent sales cannot oversell
        prod_stmt = (
            select(Product)
            .where(
                Product.id == payload.product_id,
                Product.shop_id == shop_id,
            )
            .with_for_update()
        )
        product = (await db.execute(prod_stmt)).scalar_one_or_none()
        if product is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Product not found in your shop",
            )

        if product.quantity_in_stock < payload.quantity_sold:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Insufficient stock: only {product.quantity_in_stock} left",
            )

        product.quantity_in_stock -= payload.quantity_sold
        line_total = (Decimal(product.unit_price) * Decimal(payload.quantity_sold)).quantize(Decimal("0.01"))

        sale = Sale(
            shop_id=shop_id,
            product_id=product.id,
            recorded_by_user_id=current_user.id,
            quantity_sold=payload.quantity_sold,
            unit_price=product.unit_price,
            total_amount=line_total,
        )
        db.add(sale)

        should_alert = product.quantity_in_stock <= product.reorder_threshold
        alert_product_name = product.name
        alert_sku = product.sku
        alert_stock = product.quantity_in_stock
        alert_threshold = product.reorder_threshold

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

    return sale