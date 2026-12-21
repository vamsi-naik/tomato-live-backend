"""Concurrent dispatch workload generator (default: 300 orders, 100 riders).

Run from the project root with PostgreSQL, Redis and the API already running:
    python scripts/simulator.py --orders 300 --riders 100 --duration-check
"""
import argparse
import asyncio
import json
import time
import uuid
from collections import Counter

import httpx

from app.config import settings
from app.logic import webhook_signature


async def run(args) -> None:
    base_url = args.base_url.rstrip("/")
    semaphore = asyncio.Semaphore(args.concurrency)
    async with httpx.AsyncClient(base_url=base_url, timeout=60.0) as client:
        actor_response = await client.post(
            "/api/eval/actors",
            json={
                "riders": args.riders,
                "restaurants": args.restaurants,
                "customers": args.orders,
                "near": {"lat": args.lat, "lng": args.lng},
                "rider_capacity": args.rider_capacity,
            },
        )
        actor_response.raise_for_status()
        actors = actor_response.json()

        async def send_location(rider):
            async with semaphore:
                response = await client.post(
                    f"/api/riders/{rider['id']}/location",
                    headers={"Authorization": f"Bearer {rider['token']}"},
                    json={"lat": args.lat, "lng": args.lng},
                )
                response.raise_for_status()

        await asyncio.gather(*(send_location(rider) for rider in actors["riders"]))

        async def create_pay_and_ready(index):
            async with semaphore:
                customer = actors["customers"][index]
                restaurant = actors["restaurants"][index % len(actors["restaurants"])]
                auth = {"Authorization": f"Bearer {customer['token']}"}
                idem = f"sim-{uuid.uuid4()}"
                order_body = {
                    "restaurant_id": restaurant["id"],
                    "total": 99.5,
                    "pickup_lat": args.lat,
                    "pickup_lng": args.lng,
                    "drop_lat": args.lat + 0.01,
                    "drop_lng": args.lng + 0.01,
                }
                response = await client.post(
                    "/api/orders",
                    headers={**auth, "Idempotency-Key": idem},
                    json=order_body,
                )
                response.raise_for_status()
                order_id = response.json()["id"]

                event = {
                    "id": f"sim-payment-{uuid.uuid4()}",
                    "type": "payment.succeeded",
                    "data": {"order_id": order_id, "amount": 99.5},
                }
                timestamp = str(int(time.time()))
                raw = json.dumps(event, separators=(",", ":")).encode("utf-8")
                signature = webhook_signature(settings.webhook_secret, timestamp, raw)
                payment = await client.post(
                    "/api/payments/webhook",
                    content=raw,
                    headers={
                        "Content-Type": "application/json",
                        "X-Signature": f"t={timestamp},v1={signature}",
                    },
                )
                payment.raise_for_status()

                ready = await client.post(
                    f"/api/orders/{order_id}/status",
                    headers={"Authorization": f"Bearer {restaurant['token']}"},
                    json={"status": "READY"},
                )
                ready.raise_for_status()
                return order_id

        started = time.perf_counter()
        order_ids = await asyncio.gather(
            *(create_pay_and_ready(index) for index in range(args.orders))
        )
        creation_seconds = time.perf_counter() - started
        await asyncio.sleep(args.wait_seconds)

        async def accept_rider_offers(rider):
            async with semaphore:
                headers = {"Authorization": f"Bearer {rider['token']}"}
                response = await client.get(f"/api/riders/{rider['id']}/offers", headers=headers)
                response.raise_for_status()
                offers = response.json().get("offers", [])
                results = []
                for offer in offers:
                    accept = await client.post(
                        f"/api/riders/{rider['id']}/offers/{offer['offer_id']}/accept",
                        headers=headers,
                    )
                    results.append((offer["order_id"], accept.status_code))
                return results

        rider_results = await asyncio.gather(
            *(accept_rider_offers(rider) for rider in actors["riders"])
        )
        accepted = [order_id for result in rider_results for order_id, code in result if code == 200]
        status_counts = Counter(code for result in rider_results for _, code in result)
        duplicates = len(accepted) - len(set(accepted))

        print(f"Orders created, paid and marked READY: {len(order_ids)}")
        print(f"Riders online: {len(actors['riders'])}")
        print(f"Concurrent creation phase: {creation_seconds:.2f}s")
        print(f"Offers accepted: {len(accepted)}")
        print(f"Duplicate accepted order IDs: {duplicates}")
        print(f"Acceptance response codes: {dict(status_counts)}")
        if duplicates:
            raise RuntimeError("Duplicate order acceptance detected")
        print("Note: this is a functional workload check, not a production throughput benchmark.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--orders", type=int, default=300)
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument("--restaurants", type=int, default=10)
    parser.add_argument("--rider-capacity", type=int, default=2)
    parser.add_argument("--lat", type=float, default=12.9716)
    parser.add_argument("--lng", type=float, default=77.5946)
    parser.add_argument("--wait-seconds", type=int, default=5)
    parser.add_argument("--concurrency", type=int, default=50)
    args = parser.parse_args()
    if not 1 <= args.orders <= 1000:
        parser.error("--orders must be between 1 and 1000")
    if not 1 <= args.riders <= 500:
        parser.error("--riders must be between 1 and 500")
    if not 1 <= args.restaurants <= 100:
        parser.error("--restaurants must be between 1 and 100")
    if not 1 <= args.rider_capacity <= 10:
        parser.error("--rider-capacity must be between 1 and 10")
    if not 1 <= args.concurrency <= 200:
        parser.error("--concurrency must be between 1 and 200")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
