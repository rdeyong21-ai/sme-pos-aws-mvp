import asyncio
from decimal import Decimal
from sqlalchemy import text
from app.core.database import AsyncSessionLocal
from app.core.security import hash_password

async def seed():
    async with AsyncSessionLocal() as db:
        async with db.begin():
            shop_id = (
                await db.execute(
                    text("""
                        INSERT INTO shops (name, location, owner_phone)
                        VALUES ('Molyko Smart Mini-Mart', 'Buea, Cameroon', '+237670000000')
                        RETURNING id
                    """)
                )
            ).scalar_one()

            await db.execute(
                text("""
                    INSERT INTO users (shop_id, full_name, email, password_hash, role)
                    VALUES
                        (:shop_id, 'Shop Owner', 'owner@bueasmart.cm', :owner_pw, 'OWNER'),
                        (:shop_id, 'POS Attendant', 'attendant@bueasmart.cm', :att_pw, 'ATTENDANT')
                """),
                {
                    "shop_id": shop_id,
                    "owner_pw": hash_password("OwnerPass123!"),
                    "att_pw": hash_password("AttendantPass123!"),
                },
            )

            await db.execute(
                text("""
                    INSERT INTO products (shop_id, name, sku, cost_price, selling_price, stock_qty, reorder_level)
                    VALUES
                        (:shop_id, 'Top Rice 5kg', 'RICE-5KG', :c1, :s1, 20, 5),
                        (:shop_id, 'Mayor Cooking Oil 1L', 'OIL-1L', :c2, :s2, 15, 4),
                        (:shop_id, 'Peak Milk Tin 400g', 'MILK-400G', :c3, :s3, 8, 3)
                """),
                {
                    "shop_id": shop_id,
                    "c1": Decimal("4200.00"), "s1": Decimal("5000.00"),
                    "c2": Decimal("1500.00"), "s2": Decimal("1800.00"),
                    "c3": Decimal("1100.00"), "s3": Decimal("1400.00"),
                },
            )
    print("Seeded sample Buea shop, OWNER (owner@bueasmart.cm), ATTENDANT (attendant@bueasmart.cm), and products.")

if name == "main":
    asyncio.run(seed())
