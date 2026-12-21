"""Send a signed test payment webhook to a running Tomato Live API."""
import argparse
import json
import time
import urllib.error
import urllib.request
import uuid

from app.logic import webhook_signature
from app.config import settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--order-id", required=True, help="Existing order UUID")
    parser.add_argument("--amount", required=True, type=float, help="Exact order total")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()

    secret = settings.webhook_secret
    timestamp = str(int(time.time()))
    payload = {
        "id": f"payment-event-{uuid.uuid4()}",
        "type": "payment.succeeded",
        "data": {"order_id": args.order_id, "amount": args.amount},
    }
    raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    signature = webhook_signature(secret, timestamp, raw_body)

    request = urllib.request.Request(
        f"{args.base_url.rstrip('/')}/api/payments/webhook",
        data=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Signature": f"t={timestamp},v1={signature}",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            print("Status:", response.status)
            print("Response:", response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        print("Status:", error.code)
        print("Response:", error.read().decode("utf-8"))
        raise SystemExit(1)
    except Exception as error:
        print("Request failed:", error)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
