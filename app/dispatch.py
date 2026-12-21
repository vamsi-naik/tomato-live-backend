"""Concurrent rider dispatch with database-backed capacity reservations."""
import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.config import settings
from app.db import SessionLocal
from app.logic import has_capacity
from app.models import Actor, Event, Offer, Order
from app.queue import redis

logger = logging.getLogger(__name__)


async def _nearby_online_riders(order: Order) -> list[tuple[float, str]]:
    """Use Redis GEOSEARCH rather than scanning every rider with N round trips."""
    matches = await redis.geosearch(
        "riders:geo",
        longitude=order.pickup_lng,
        latitude=order.pickup_lat,
        radius=max(settings.dispatch_search_radius_km, 1.0),
        unit="km",
        sort="ASC",
        count=max(settings.dispatch_candidate_limit, 1),
        withdist=True,
    )
    if not matches:
        return []

    # Pipeline TTL checks to avoid one Redis round-trip per candidate.
    pipe = redis.pipeline(transaction=False)
    for member, _distance in matches:
        pipe.ttl(f"rider:seen:{member}")
    ttls = await pipe.execute()

    candidates: list[tuple[float, str]] = []
    for (member, distance_km), ttl in zip(matches, ttls):
        if int(ttl) <= 0:
            continue
        candidates.append((float(distance_km) * 1000.0, str(member)))
    return candidates


async def dispatch_one(order_id: str) -> None:
    """Create one offer for the nearest eligible rider, reserving capacity.

    All dispatch workers lock the order first and a rider second. Offer
    acceptance uses the same lock order. The rider row lock serializes capacity
    reservations across different orders; pending offers count against capacity.
    """
    async with SessionLocal() as db:
        async with db.begin():
            order = await db.scalar(
                select(Order).where(Order.id == order_id).with_for_update()
            )
            if not order or order.status != "READY" or order.rider_id:
                return

            now = datetime.now(timezone.utc)
            pending_offer = await db.scalar(
                select(Offer.id).where(
                    Offer.order_id == order.id,
                    Offer.status == "PENDING",
                    Offer.expires_at > now,
                ).limit(1)
            )
            if pending_offer:
                return

            # Clear stale reservations before inserting a replacement offer;
            # this also satisfies the partial unique index on pending offers.
            await db.execute(
                update(Offer)
                .where(
                    Offer.order_id == order.id,
                    Offer.status == "PENDING",
                    Offer.expires_at <= now,
                )
                .values(status="EXPIRED")
            )

            previously_offered = set(
                (await db.scalars(select(Offer.rider_id).where(Offer.order_id == order.id))).all()
            )
            candidates = await _nearby_online_riders(order)
            candidates.sort(key=lambda item: (item[0], item[1]))

            selected_rider_id = None
            for _distance, candidate_id in candidates:
                if candidate_id in previously_offered:
                    continue

                # A rider row is the serialization point for all reservations.
                rider = await db.scalar(
                    select(Actor)
                    .where(
                        Actor.id == candidate_id,
                        Actor.role == "rider",
                        Actor.active.is_(True),
                    )
                    .with_for_update(skip_locked=True)
                )
                if not rider:
                    continue

                active_orders = (
                    await db.scalars(
                        select(Order.id).where(
                            Order.rider_id == rider.id,
                            Order.status.in_(["READY", "PICKED_UP"]),
                        )
                    )
                ).all()
                pending_offers = (
                    await db.scalars(
                        select(Offer.id).where(
                            Offer.rider_id == rider.id,
                            Offer.status == "PENDING",
                            Offer.expires_at > now,
                        )
                    )
                ).all()
                if has_capacity(len(active_orders), len(pending_offers), rider.capacity):
                    selected_rider_id = rider.id
                    break

            if not selected_rider_id:
                return

            offer = Offer(
                order_id=order.id,
                rider_id=selected_rider_id,
                expires_at=now + timedelta(seconds=settings.offer_ttl_seconds),
            )
            db.add(offer)
            await db.flush()
            db.add(
                Event(
                    order_id=order.id,
                    kind="offer.created",
                    payload={"rider_id": selected_rider_id, "offer_id": offer.id},
                )
            )


async def worker() -> None:
    while True:
        item = None
        try:
            item = await redis.blpop("dispatch:queue", timeout=5)
            if not item:
                continue
            payload = json.loads(item[1])
            order_id = payload.get("order_id")
            if order_id:
                await dispatch_one(order_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Dispatch worker failed")
            if item:
                try:
                    await redis.rpush("dispatch:queue", item[1])
                except Exception:
                    logger.exception("Could not return dispatch task to queue")
            await asyncio.sleep(0.25)


async def expiry_worker() -> None:
    while True:
        try:
            async with SessionLocal() as db:
                now = datetime.now(timezone.utc)
                expired = (
                    await db.scalars(
                        select(Offer)
                        .where(Offer.status == "PENDING", Offer.expires_at < now)
                        .with_for_update(skip_locked=True)
                    )
                ).all()
                order_ids = {offer.order_id for offer in expired}
                for offer in expired:
                    offer.status = "EXPIRED"
                if expired:
                    await db.commit()
                    for order_id in order_ids:
                        await redis.rpush("dispatch:queue", json.dumps({"order_id": order_id}))
        except asyncio.CancelledError:
            raise
        except SQLAlchemyError:
            logger.exception("Offer expiry worker database error")
        except Exception:
            logger.exception("Offer expiry worker failed")
        await asyncio.sleep(0.5)
