import asyncio
import os
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update

from app.core.database import get_db
from app.core.security import hash_password
from app.main import app
from app.models import User

API_PREFIX = "/api/v1"
TARGET_PRODUCT_ID = os.getenv(
    "TEST_PRODUCT_ID", "754f4d05-43da-4bfb-9d93-a3f89bd684e7"
)
SHOP_A_EMAIL = os.getenv("TEST_SHOP_A_EMAIL", "owner10@molyko.com")
SHOP_B_EMAIL = os.getenv("TEST_SHOP_B_EMAIL", "owner9@molyko.com")
TEST_PASSWORD = os.getenv("TEST_USER_PASSWORD", "TestPass123!")


async def set_test_password(email: str, plain_password: str) -> None:
    hashed = hash_password(plain_password)
    async for db in get_db():
        await db.execute(
            update(User)
            .where(User.email == email)
            .values(password_hash=hashed)
        )
        await db.commit()
        break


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
