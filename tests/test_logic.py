import time

from app.logic import (
    TRANSITIONS,
    delay_classification,
    distance_m,
    has_capacity,
    verify_webhook_signature,
    webhook_signature,
)


def test_order_lifecycle_transitions():
    assert "ACCEPTED" in TRANSITIONS["PLACED"]
    assert "READY" in TRANSITIONS["ACCEPTED"]
    assert "PICKED_UP" in TRANSITIONS["READY"]
    assert "DELIVERED" in TRANSITIONS["PICKED_UP"]
    assert TRANSITIONS["DELIVERED"] == set()
    assert TRANSITIONS["CANCELLED"] == set()


def test_haversine_distance():
    assert distance_m(12.0, 77.0, 12.0, 77.0) == 0
    # Roughly 111 km per degree of latitude.
    assert 110_000 < distance_m(0, 0, 1, 0) < 112_000


def test_webhook_signature_accepts_valid_request():
    secret = "test-secret"
    timestamp = str(int(time.time()))
    body = b'{"id":"evt-1","type":"payment.succeeded"}'
    signature = webhook_signature(secret, timestamp, body)
    assert verify_webhook_signature(
        secret, f"t={timestamp},v1={signature}", body
    )


def test_webhook_signature_rejects_tampering_and_expiry():
    secret = "test-secret"
    timestamp = str(int(time.time()))
    body = b'{"amount":100}'
    signature = webhook_signature(secret, timestamp, body)
    header = f"t={timestamp},v1={signature}"
    assert not verify_webhook_signature(secret, header, b'{"amount":101}')
    assert not verify_webhook_signature(
        secret, header, body, now=int(timestamp) + 301
    )
    assert not verify_webhook_signature(secret, "invalid", body)


def test_delay_classification_uses_order_state():
    assert delay_classification("READY", False)[0] == "RIDER_ASSIGNMENT"
    assert delay_classification("READY", True)[0] == "AWAITING_PICKUP"
    assert delay_classification("DELIVERED", True)[0] == "NONE"


def test_webhook_signature_rejects_wrong_secret_and_malformed_signature():
    timestamp = str(int(time.time()))
    body = b'{"id":"evt-2"}'
    signature = webhook_signature("correct-secret", timestamp, body)
    header = f"t={timestamp},v1={signature}"

    assert not verify_webhook_signature("wrong-secret", header, body)
    assert not verify_webhook_signature(
        "correct-secret", f"t={timestamp},v1=not-a-signature", body
    )


def test_delay_classification_covers_full_order_lifecycle():
    assert delay_classification("PLACED", False)[0] == "PAYMENT_PENDING"
    assert delay_classification("ACCEPTED", False)[0] == "RESTAURANT_PREPARATION"
    assert delay_classification("PICKED_UP", True)[0] == "OUT_FOR_DELIVERY"
    assert delay_classification("CANCELLED", False)[0] == "CANCELLED"


def test_pending_offers_reserve_rider_capacity():
    assert has_capacity(0, 1, 2)
    assert not has_capacity(1, 1, 2)
    assert not has_capacity(2, 0, 2)
    assert has_capacity(1, 0, 2)
