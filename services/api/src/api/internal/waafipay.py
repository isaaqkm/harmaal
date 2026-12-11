"""WaafiPay Hosted Payment Page API client."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from api.config import settings


class WaafiPayError(Exception):
    """Raised when WaafiPay cannot create a valid hosted checkout."""


def _api_url() -> str:
    return settings.waafipay_api_url


def _checkout_url(value: object) -> str:
    if not isinstance(value, str):
        raise WaafiPayError("WaafiPay did not return a checkout URL")
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    if (
        parsed.scheme != "https"
        or host != settings.waafipay_hpp_host.lower()
        or parsed.username
        or parsed.password
    ):
        raise WaafiPayError("WaafiPay returned an invalid checkout URL")
    return value


async def create_hpp_checkout(
    *,
    charge_id: int,
    callback_token: str,
    reference_id: str,
    amount: Decimal,
    description: str,
    subscription_id: str,
) -> tuple[str, str | None]:
    try:
        store_id = int(settings.waafipay_store_id)
    except ValueError as exc:
        raise WaafiPayError("WaafiPay Store ID is not configured correctly") from exc

    public_url = settings.waafipay_public_url.rstrip("/")
    callback_query = f"charge_id={charge_id}&token={callback_token}"
    success_url = f"{public_url}/api/payments/waafipay/hpp/success?{callback_query}"
    failure_url = f"{public_url}/api/payments/waafipay/hpp/failure?{callback_query}"
    payload = {
        "schemaVersion": "1.0",
        "requestId": str(uuid4()),
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S"),
        "channelName": "WEB",
        "serviceName": "HPP_PURCHASE",
        "serviceParams": {
            "merchantUid": settings.waafipay_merchant_uid,
            "storeId": store_id,
            "hppKey": settings.waafipay_hpp_key,
            "paymentMethod": "MWALLET_ACCOUNT",
            "hppSuccessCallbackUrl": success_url,
            "hppFailureCallbackUrl": failure_url,
            "hppRespDataFormat": 1,
            "payerInfo": {"subscriptionId": subscription_id},
            "transactionInfo": {
                "referenceId": reference_id,
                "amount": float(amount),
                "currency": "USD",
                "description": description[:255],
            },
        },
    }

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(_api_url(), json=payload)
            response.raise_for_status()
            body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise WaafiPayError("WaafiPay checkout request failed") from exc

    if not isinstance(body, dict) or body.get("responseCode") != "2001" or body.get("errorCode") != "0":
        raise WaafiPayError("WaafiPay rejected the checkout request")
    params = body.get("params")
    if not isinstance(params, dict):
        raise WaafiPayError("WaafiPay response is missing checkout details")
    return _checkout_url(params.get("hppUrl")), str(params.get("orderId")) if params.get("orderId") else None
