import asyncio
from decimal import Decimal

from sqlalchemy import select

from app.api.auth import hash_password
from app.core.database import AsyncSessionLocal
from app.models.models import Product, Tenant, User


async def seed() -> None:
    async with AsyncSessionLocal() as db:
        tenant = (
            await db.execute(select(Tenant).where(Tenant.name == "Buea Smart Mini-Mart"))
        ).scalar_one_or_none()

        if not tenant:
            tenant = Tenant(
                name="Buea Smart Mini-Mart",
                phone="+237600000000",
                is_active=True,
            )
            db.add(tenant)
            await db.flush()

        users_to_seed = [
            ("Shop Owner", "owner@bueasmart.cm", "OwnerPass123!", "OWNER"),
            ("POS Attendant", "attendant@bueasmart.cm", "AttendantPass123!", "ATTENDANT"),
        ]
        for full_name, email, plain_pw, role in users_to_seed:
            existing_user = (
                await db.execute(select(User).where(User.email == email))
            ).scalar_one_or_none()
            if not existing_user:
                db.add(
                    User(
                        shop_id=tenant.id,
                        full_name=full_name,
                        email=email,
                        password_hash=hash_password(plain_pw),
                        role=role,
                        is_active=True,
                    )
                )

        products_to_seed = [
            ("RICE-5KG", "Top Rice 5kg", Decimal("5000.00"), 20, 5),
            ("OIL-1L", "Mayor Cooking Oil 1L", Decimal("1800.00"), 15, 4),
            ("MILK-400G", "Peak Milk Tin 400g", Decimal("1400.00"), 8, 3),
        ]
        for sku, name, unit_price, qty, threshold in products_to_seed:
            existing_product = (
                await db.execute(
                    select(Product).where(Product.shop_id == tenant.id, Product.sku == sku)
                )
            ).scalar_one_or_none()
            if not existing_product:
                db.add(
                    Product(
                        shop_id=tenant.id,
                        sku=sku,
                        name=name,
                        unit_price=unit_price,
                        quantity_in_stock=qty,
                        reorder_threshold=threshold,
                    )
                )

        await db.commit()
        print("Seeded Buea Smart Mini-Mart tenant, users, and products.")


if __name__ == "__main__":
    asyncio.run(seed())
