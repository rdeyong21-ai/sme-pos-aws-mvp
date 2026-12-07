import logging
import os

logger = logging.getLogger(__name__)


async def send_low_stock_sms(
    *,
    shop_id: str,
    phone: str | None,
    product_name: str,
    sku: str,
    remaining_stock: int,
    reorder_threshold: int,
) -> bool:
    if not phone:
        logger.warning(
            "Low stock for shop=%s product=%s (%s), stock=%d <= threshold=%d, but tenant has no phone number.",
            shop_id,
            product_name,
            sku,
            remaining_stock,
            reorder_threshold,
        )
        return False

    message = (
        f"[Low Stock Alert] {product_name} (SKU: {sku}) is down to "
        f"{remaining_stock} unit(s) (threshold: {reorder_threshold})."
    )

    sms_webhook_url = os.getenv("SMS_WEBHOOK_URL")
    if not sms_webhook_url:
        logger.info("SMS_ALERT -> to=%s | %s", phone, message)
        logger.warning("SMS_ALERT -> to=%s | %s", phone, message)
        return True

    # Optional external HTTP gateway hook (uses stdlib urllib in a thread if configured)
    import asyncio
    import json
    from urllib.request import Request, urlopen

    def _post() -> None:
        payload = json.dumps({"to": phone, "message": message, "shop_id": shop_id}).encode("utf-8")
        req = Request(
            sms_webhook_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=10) as resp:
            resp.read()

    try:
        await asyncio.to_thread(_post)
        return True
    except Exception as exc:
        logger.error("Failed sending low-stock SMS to %s: %s", phone, exc)
        return False