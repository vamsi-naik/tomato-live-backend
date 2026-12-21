"""Pure business logic helpers (kept independent for fast unit testing)."""
import hashlib
import hmac
import math
import time
from typing import Final


TRANSITIONS: Final[dict[str, set[str]]] = {
    "PLACED": {"ACCEPTED", "CANCELLED"},
    "ACCEPTED": {"READY", "CANCELLED"},
    "READY": {"PICKED_UP", "CANCELLED"},
    "PICKED_UP": {"DELIVERED"},
    "DELIVERED": set(),
    "CANCELLED": set(),
}


def distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in metres using the Haversine formula."""
    radius = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(min(1.0, a)))


def webhook_signature(secret: str, timestamp: str, raw_body: bytes) -> str:
    message = timestamp.encode("utf-8") + b"." + raw_body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_webhook_signature(
    secret: str,
    header: str,
    raw_body: bytes,
    *,
    now: float | None = None,
    tolerance_seconds: int = 300,
) -> bool:
    try:
        parts = dict(part.split("=", 1) for part in header.split(","))
        timestamp = parts["t"]
        signature = parts["v1"]
        ts = int(timestamp)
    except (ValueError, KeyError, TypeError):
        return False

    current = time.time() if now is None else now
    if abs(current - ts) > tolerance_seconds:
        return False
    if len(signature) != 64:
        return False
    expected = webhook_signature(secret, timestamp, raw_body)
    return hmac.compare_digest(expected, signature)


def delay_classification(status: str, rider_assigned: bool) -> tuple[str, str]:
    """Return a deterministic, database-grounded status label and explanation."""
    if status == "PLACED":
        return "PAYMENT_PENDING", "Payment has not yet been confirmed."
    if status == "ACCEPTED":
        return "RESTAURANT_PREPARATION", "Payment is confirmed; the restaurant needs to prepare the order."
    if status == "READY" and not rider_assigned:
        return "RIDER_ASSIGNMENT", "The order is ready and is waiting for an available rider."
    if status == "READY" and rider_assigned:
        return "AWAITING_PICKUP", "A rider has accepted the delivery and is heading to the restaurant."
    if status == "PICKED_UP":
        return "OUT_FOR_DELIVERY", "The rider has picked up the order."
    if status == "DELIVERED":
        return "NONE", "The order has been delivered."
    if status == "CANCELLED":
        return "CANCELLED", "The order has been cancelled."
    return "UNKNOWN", "The order status is not recognized."


def has_capacity(active_orders: int, pending_offers: int, capacity: int) -> bool:
    """Pending offers reserve a slot just like an assigned active order."""
    return active_orders + pending_offers < capacity
