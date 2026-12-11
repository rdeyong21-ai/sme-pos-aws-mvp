import uuid
from app.core.database import engine
from decimal import Decimal
from sqlalchemy.pool import NullPool
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from app.core.config import settings
import asyncio
import os
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, delete, update

from app.core.database import get_db
from app.core.security import hash_password
from app.main import app
from app.models import Sale, Product, User

API_PREFIX = "/api/v1"
TARGET_PRODUCT_ID = os.getenv(
    "TEST_PRODUCT_ID", "754f4d05-43da-4bfb-9d93-a3f89bd684e7"
)
SHOP_A_EMAIL = os.getenv("TEST_SHOP_A_EMAIL", "owner10@molyko.com")
SHOP_B_EMAIL = os.getenv("TEST_SHOP_B_EMAIL", "owner9@molyko.com")
TEST_PASSWORD = os.getenv("TEST_USER_PASSWORD", "TestPass123!")


async def cleanup_constraint_test_products() -> None:
    test_engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    TestSession = async_sessionmaker(bind=test_engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with TestSession() as db:
            sku_filter = Product.sku.like("SKU-CHECK-900%") | Product.sku.like("SKU-HYST-%")
            subq = select(Product.id).where(sku_filter)
            await db.execute(delete(Sale).where(Sale.product_id.in_(subq)))
            await db.execute(delete(Product).where(sku_filter))
            await db.commit()
    finally:
        await test_engine.dispose()


async def set_test_password(email: str, plain_password: str) -> None:
    hashed = hash_password(plain_password)
    test_engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    TestSession = async_sessionmaker(bind=test_engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with TestSession() as db:
            await db.execute(
                update(User)
                .where(User.email == email)
                .values(password_hash=hashed)
            )
            await db.commit()
    finally:
        await test_engine.dispose()


async def login_and_get_token(client: AsyncClient, email: str, password: str) -> str:
    resp = await client.post(
        f"{API_PREFIX}/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200, f"Login failed for {email}: {resp.text}"
    data = resp.json()
    token = data.get("access_token") or data.get("token")
    assert token, f"No token returned in login payload: {data}"
    return token


@pytest.mark.asyncio
async def test_inventory_restock_sale_concurrency_and_isolation():
    await set_test_password(SHOP_A_EMAIL, TEST_PASSWORD)
    await set_test_password(SHOP_B_EMAIL, TEST_PASSWORD)
    await cleanup_constraint_test_products()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            token_a = await login_and_get_token(client, SHOP_A_EMAIL, TEST_PASSWORD)
            token_b = await login_and_get_token(client, SHOP_B_EMAIL, TEST_PASSWORD)

            headers_a = {"Authorization": f"Bearer {token_a}"}
            headers_b = {"Authorization": f"Bearer {token_b}"}

            # 1. Cross-tenant isolation check (Shop B trying to restock Shop A's product)
            cross_resp = await client.post(
                f"{API_PREFIX}/products/{TARGET_PRODUCT_ID}/restock",
                headers=headers_b,
                json={"quantity_added": 1},
            )
            assert cross_resp.status_code in (403, 404), (
                f"Expected 403/404 for cross-tenant access, got {cross_resp.status_code}: {cross_resp.text}"
            )

            # 2. Restock +10
            restock_resp = await client.post(
                f"{API_PREFIX}/products/{TARGET_PRODUCT_ID}/restock",
                headers=headers_a,
                json={"quantity_added": 10},
            )
            assert restock_resp.status_code == 200, restock_resp.text
            restocked_stock = restock_resp.json()["quantity_in_stock"]

            # 3. Sale dropping stock to 4 (below reorder threshold of 5)
            target_after_sale = 4
            qty_to_sell = restocked_stock - target_after_sale
            assert qty_to_sell > 0, f"Unexpected stock {restocked_stock} before sale"

            sale_resp = await client.post(
                f"{API_PREFIX}/sales",
                headers=headers_a,
                json={"product_id": TARGET_PRODUCT_ID, "quantity_sold": qty_to_sell},
            )
            assert sale_resp.status_code in (200, 201), sale_resp.text

            # 4. Oversell check: 4 units left, attempt to sell 5
            oversell_resp = await client.post(
                f"{API_PREFIX}/sales",
                headers=headers_a,
                json={"product_id": TARGET_PRODUCT_ID, "quantity_sold": 5},
            )
            assert oversell_resp.status_code in (400, 409, 422), oversell_resp.text

            # 5. Concurrent race test: two simultaneous 3-unit sales when 4 remain
            r1, r2 = await asyncio.gather(
                client.post(f"{API_PREFIX}/sales",
                    headers=headers_a,
                    json={"product_id": TARGET_PRODUCT_ID, "quantity_sold": 3},
                ),
                client.post(
                    f"{API_PREFIX}/sales",
                    headers=headers_a,
                    json={"product_id": TARGET_PRODUCT_ID, "quantity_sold": 3},
                ),
            )
            statuses = sorted([r1.status_code, r2.status_code])
            assert statuses[0] in (200, 201), f"Expected one sale to succeed, got {statuses}"
            assert statuses[1] in (400, 409, 422), f"Expected second sale to fail, got {statuses}"


@pytest.mark.asyncio
async def test_product_and_sale_constraints():
    await set_test_password(SHOP_A_EMAIL, TEST_PASSWORD)
    await set_test_password(SHOP_B_EMAIL, TEST_PASSWORD)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        token_a = await login_and_get_token(client, SHOP_A_EMAIL, TEST_PASSWORD)
        token_b = await login_and_get_token(client, SHOP_B_EMAIL, TEST_PASSWORD)

    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    unique_sku = "SKU-CHECK-9001"
    valid_payload = {
        "sku": unique_sku,
        "name": "Constraint Test Item",
        "unit_price": 1500.0,
        "quantity_in_stock": 10,
        "reorder_threshold": 3,
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        # 1. Create product in Shop A
        r_create = await client.post(f"{API_PREFIX}/products", headers=headers_a, json=valid_payload)
        assert r_create.status_code in (200, 201), r_create.text

        # 2. Duplicate SKU in same shop (Shop A) should fail
        r_dup_a = await client.post(f"{API_PREFIX}/products", headers=headers_a, json=valid_payload)
        assert r_dup_a.status_code in (400, 409, 422), r_dup_a.text

        # 3. Same SKU in different shop (Shop B) should succeed
        r_dup_b = await client.post(f"{API_PREFIX}/products", headers=headers_b, json=valid_payload)
        assert r_dup_b.status_code in (200, 201), r_dup_b.text

        # 4. Invalid product fields (non-positive price, negative stock, negative threshold)
        bad_products = [
            {**valid_payload, "sku": "SKU-CHECK-9002", "unit_price": 0},
            {**valid_payload, "sku": "SKU-CHECK-9003", "unit_price": -50},
            {**valid_payload, "sku": "SKU-CHECK-9004", "quantity_in_stock": -1},
            {**valid_payload, "sku": "SKU-CHECK-9005", "reorder_threshold": -1},
        ]
        for payload in bad_products:
            r_bad = await client.post(f"{API_PREFIX}/products", headers=headers_a, json=payload)
            assert r_bad.status_code in (400, 422), f"Expected failure for {payload}: {r_bad.status_code} {r_bad.text}"

        # 5. Invalid sale quantity (<= 0)
        for bad_qty in (0, -2):
            r_sale = await client.post(
                f"{API_PREFIX}/sales",
                headers=headers_a,
                json={"product_id": TARGET_PRODUCT_ID, "quantity_sold": bad_qty},
            )
            assert r_sale.status_code in (400, 422), f"Expected failure for qty={bad_qty}: {r_sale.status_code} {r_sale.text}"


@pytest.mark.asyncio
async def test_sale_stock_deduction_and_isolation() -> None:
    await set_test_password(SHOP_A_EMAIL, TEST_PASSWORD)
    await set_test_password(SHOP_B_EMAIL, TEST_PASSWORD)

    test_engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    TestSession = async_sessionmaker(bind=test_engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with TestSession() as db:
            sale_products = (
                await db.execute(select(Product.id).where(Product.sku.like("SKU-SALE-900%")))
            ).scalars().all()
            if sale_products:
                await db.execute(delete(Sale).where(Sale.product_id.in_(sale_products)))
                await db.execute(delete(Product).where(Product.id.in_(sale_products)))
                await db.commit()
    finally:
        await test_engine.dispose()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        token_a = await login_and_get_token(client, SHOP_A_EMAIL, TEST_PASSWORD)
        token_b = await login_and_get_token(client, SHOP_B_EMAIL, TEST_PASSWORD)
        headers_a = {"Authorization": f"Bearer {token_a}"}
        headers_b = {"Authorization": f"Bearer {token_b}"}

        r_prod = await client.post(
            f"{API_PREFIX}/products",
            headers=headers_a,
            json={
                "sku": "SKU-SALE-9001",
                "name": "Sale Flow Test Item",
                "unit_price": "15.00",
                "quantity_in_stock": 10,
                "reorder_threshold": 4,
            },
        )
        assert r_prod.status_code in (200, 201), r_prod.text
        product_id = r_prod.json()["id"]

        r_ok = await client.post(
            f"{API_PREFIX}/sales",
            headers=headers_a,
            json={"product_id": product_id, "quantity_sold": 3},
        )
        assert r_ok.status_code in (200, 201), r_ok.text
        sale_data = r_ok.json()
        assert sale_data["quantity_sold"] == 3
        assert Decimal(str(sale_data["total_amount"])) == Decimal("45.00")

        r_after = await client.get(f"{API_PREFIX}/products", headers=headers_a)
        assert r_after.status_code == 200, r_after.text
        target_a = next((p for p in r_after.json() if p["id"] == product_id), None)
        assert target_a is not None
        assert target_a["quantity_in_stock"] == 7

        r_over = await client.post(
            f"{API_PREFIX}/sales",
            headers=headers_a,
            json={"product_id": product_id, "quantity_sold": 8},
        )
        assert r_over.status_code == 400, r_over.text

        r_after_over = await client.get(f"{API_PREFIX}/products", headers=headers_a)
        assert r_after_over.status_code == 200, r_after_over.text
        target_after_over = next((p for p in r_after_over.json() if p["id"] == product_id), None)
        assert target_after_over is not None
        assert target_after_over["quantity_in_stock"] == 7

        r_cross = await client.post(
            f"{API_PREFIX}/sales",
            headers=headers_b,
            json={"product_id": product_id, "quantity_sold": 1},
        )
        assert r_cross.status_code == 404, r_cross.text

    await engine.dispose()

    
    test_engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    TestSession = async_sessionmaker(bind=test_engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with TestSession() as db:
            sale_products = (await db.execute(select(Product.id).where(Product.sku.like("SKU-SALE-900%")))
            ).scalars().all()
            if sale_products:
                await db.execute(delete(Sale).where(Sale.product_id.in_(sale_products)))
                await db.execute(delete(Product).where(Product.id.in_(sale_products)))
                await db.commit()
    finally:
        await test_engine.dispose()

@pytest.mark.asyncio
async def test_low_stock_alert_and_deduplication(monkeypatch):
    sms_calls = []

    async def fake_send_low_stock_sms(**kwargs):
        sms_calls.append(kwargs)
        return True

    monkeypatch.setattr("app.api.routes.send_low_stock_sms", fake_send_low_stock_sms)

    await set_test_password(SHOP_A_EMAIL, TEST_PASSWORD)
    await cleanup_constraint_test_products()

    sku = f"SKU-SALE-LOW-{uuid.uuid4().hex[:8].upper()}"
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            token = await login_and_get_token(client, SHOP_A_EMAIL, TEST_PASSWORD)
            headers = {"Authorization": f"Bearer {token}"}

            r_create = await client.post(
                f"{API_PREFIX}/products",
                headers=headers,
                json={
                    "name": "Low Stock Alert Item",
                    "sku": sku,
                    "unit_price": "10.00",
                    "quantity_in_stock": 6,
                    "reorder_threshold": 5,
                },
            )
            assert r_create.status_code in (200, 201), r_create.text
            product_id = r_create.json()["id"]

            # 1st sale: 6 -> 5 (crosses threshold downward) -> triggers alert + SMS once
            r_sale_1 = await client.post(
                f"{API_PREFIX}/sales",
                headers=headers,
                json={"product_id": product_id, "quantity_sold": 1},
            )
            assert r_sale_1.status_code in (200, 201), r_sale_1.text
            data_1 = r_sale_1.json()
            assert data_1["remaining_stock"] == 5
            assert data_1["low_stock_alert_triggered"] is True
            assert len(sms_calls) == 1
            assert sms_calls[0]["sku"] == sku
            assert sms_calls[0]["remaining_stock"] == 5
            assert sms_calls[0]["reorder_threshold"] == 5

            # 2nd sale: 5 -> 4 (already at/below threshold) -> alert flag True, no duplicate SMS
            r_sale_2 = await client.post(
                f"{API_PREFIX}/sales",
                headers=headers,
                json={"product_id": product_id, "quantity_sold": 1},
            )
            assert r_sale_2.status_code in (200, 201), r_sale_2.text
            data_2 = r_sale_2.json()
            assert data_2["remaining_stock"] == 4
            assert data_2["low_stock_alert_triggered"] is False
            assert len(sms_calls) == 1
    finally:
        await cleanup_constraint_test_products()
        await engine.dispose()

@pytest.mark.asyncio
async def test_restock_resets_low_stock_alert_cycle(monkeypatch):
    sms_calls = []

    async def fake_send_low_stock_sms(**kwargs):
        sms_calls.append(kwargs)
        return True

    monkeypatch.setattr("app.api.routes.send_low_stock_sms", fake_send_low_stock_sms)
    monkeypatch.setattr("app.services.sms.send_low_stock_sms", fake_send_low_stock_sms)

    from uuid import uuid4
    sku = f"SKU-HYST-{uuid4().hex[:8].upper()}"
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        try:
            token = await login_and_get_token(client, SHOP_A_EMAIL, TEST_PASSWORD)
            headers = {"Authorization": f"Bearer {token}"}

            r_create = await client.post(
                f"{API_PREFIX}/products",
                headers=headers,
                json={
                    "name": "Hysteresis Test Item",
                    "sku": sku,
                    "unit_price": "15.00",
                    "quantity_in_stock": 6,
                    "reorder_threshold": 5,
                },
            )
            assert r_create.status_code in (200, 201), r_create.text
            product_id = r_create.json()["id"]

            # 1st sale: 6 -> 5 (crosses downward) => alert True, SMS #1
            r_s1 = await client.post(
                f"{API_PREFIX}/sales",
                headers=headers,
                json={"product_id": product_id, "quantity_sold": 1},
            )
            assert r_s1.status_code in (200, 201), r_s1.text
            d1 = r_s1.json()
            assert d1["remaining_stock"] == 5
            assert d1["low_stock_alert_triggered"] is True
            assert len(sms_calls) == 1

            # 2nd sale: 5 -> 4 (already at/below threshold) => alert False, no duplicate SMS
            r_s2 = await client.post(
                f"{API_PREFIX}/sales",
                headers=headers,
                json={"product_id": product_id, "quantity_sold": 1},
            )
            assert r_s2.status_code in (200, 201), r_s2.text
            d2 = r_s2.json()
            assert d2["remaining_stock"] == 4
            assert d2["low_stock_alert_triggered"] is False
            assert len(sms_calls) == 1

            # Restock: 4 + 4 -> 8 (above threshold 5)
            r_restock = await client.post(
                f"{API_PREFIX}/products/{product_id}/restock",
                headers=headers,
                json={"quantity_added": 4},
            )
            assert r_restock.status_code in (200, 201), r_restock.text
            assert r_restock.json()["quantity_in_stock"] == 8# 3rd sale: 8 -> 5 (crosses downward again) => alert True, SMS #2
            r_s3 = await client.post(
                f"{API_PREFIX}/sales",
                headers=headers,
                json={"product_id": product_id, "quantity_sold": 3},
            )
            assert r_s3.status_code in (200, 201), r_s3.text
            d3 = r_s3.json()
            assert d3["remaining_stock"] == 5
            assert d3["low_stock_alert_triggered"] is True
            assert len(sms_calls) == 2
            assert sms_calls[1]["remaining_stock"] == 5
        finally:
            await cleanup_constraint_test_products()
            await engine.dispose()

