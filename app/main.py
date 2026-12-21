import asyncio
import json
import logging
import re
import time
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import Base, SessionLocal, engine, get_db
from app.dispatch import expiry_worker, worker
from app.logic import delay_classification, distance_m, verify_webhook_signature
from app.models import Actor, Event, Idempotency, Offer, Order, WebhookEvent
from app.queue import enqueue_dispatch, redis
from app.schemas import ActorCounts, AskRequest, LocationPing, OrderCreate, StatusUpdate
from app.security import create_token, current_actor, require


logger = logging.getLogger(__name__)
app = FastAPI(
    title="Tomato Live API",
    version="1.1.0",
    description="Order lifecycle, rider dispatch, live tracking and signed payment webhooks.",
)
worker_tasks: list[asyncio.Task] = []


@app.on_event("startup")
async def startup() -> None:
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    await redis.ping()
    worker_tasks.extend(
        asyncio.create_task(worker(), name=f"dispatch-worker-{index + 1}")
        for index in range(max(1, settings.dispatch_workers))
    )
    worker_tasks.append(asyncio.create_task(expiry_worker(), name="offer-expiry-worker"))


@app.on_event("shutdown")
async def shutdown() -> None:
    for task in worker_tasks:
        task.cancel()
    if worker_tasks:
        await asyncio.gather(*worker_tasks, return_exceptions=True)
    worker_tasks.clear()
    await redis.aclose()
    await engine.dispose()


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    detail = (
        exc.detail
        if isinstance(exc.detail, dict)
        else {"error": "request_error", "message": str(exc.detail)}
    )
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": detail.get("error", "request_error"),
            "message": detail.get("message", "Request failed"),
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={
            "error": "validation_error",
            "message": "Request validation failed",
            "details": jsonable_encoder(exc.errors()),
        },
    )


@app.get("/health")
async def health(db: AsyncSession = Depends(get_db)):
    await db.execute(text("SELECT 1"))
    await redis.ping()
    return {"status": "ok", "database": "ok", "redis": "ok"}


@app.post("/api/orders", status_code=201)
async def create_order(
    body: OrderCreate,
    response: Response,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=200),
    actor: Actor = Depends(require("customer")),
    db: AsyncSession = Depends(get_db),
):
    # Scope the client key to its customer so another customer cannot collide with it.
    scoped_key = f"{actor.id}:{idempotency_key}"
    prior = await db.get(Idempotency, scoped_key)
    if prior:
        order = await db.get(Order, prior.order_id)
        if order:
            response.status_code = 200
            return {"id": order.id, "status": order.status, "total": order.total}

    restaurant = await db.get(Actor, body.restaurant_id)
    if not restaurant or restaurant.role != "restaurant" or not restaurant.active:
        raise HTTPException(
            400,
            detail={"error": "invalid_restaurant", "message": "Restaurant not found or inactive"},
        )

    order = Order(
        customer_id=actor.id,
        restaurant_id=body.restaurant_id,
        total=body.total,
        pickup_lat=body.pickup_lat,
        pickup_lng=body.pickup_lng,
        drop_lat=body.drop_lat,
        drop_lng=body.drop_lng,
    )
    db.add(order)
    await db.flush()
    db.add(Idempotency(key=scoped_key, order_id=order.id))
    try:
        await db.commit()
    except IntegrityError:
        # Another request with the same key may have committed concurrently.
        await db.rollback()
        prior = await db.get(Idempotency, scoped_key)
        if not prior:
            raise
        existing = await db.get(Order, prior.order_id)
        if not existing:
            raise HTTPException(500, detail="Idempotency record points to a missing order")
        response.status_code = 200
        return {"id": existing.id, "status": existing.status, "total": existing.total}

    return {"id": order.id, "status": order.status, "total": order.total}


@app.post("/api/orders/{order_id}/status")
async def update_status(
    order_id: str,
    body: StatusUpdate,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    order = await db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if not order:
        raise HTTPException(404, detail={"error": "not_found", "message": "Order not found"})

    next_status = body.status
    if actor.role == "customer":
        if actor.id != order.customer_id:
            raise HTTPException(403, detail="Not your order")
        if next_status != "CANCELLED" or order.status != "PLACED" or order.payment_status == "PAID":
            raise HTTPException(409, detail="Customers can only cancel an unpaid order before payment")
    elif actor.role == "restaurant":
        if actor.id != order.restaurant_id:
            raise HTTPException(403, detail="Not your order")
        if next_status == "READY":
            if order.status != "ACCEPTED":
                raise HTTPException(409, detail="Only a paid, accepted order can be marked READY")
        elif next_status == "CANCELLED":
            if order.status not in ("ACCEPTED", "READY") or order.rider_id:
                raise HTTPException(409, detail="This order can no longer be cancelled by the restaurant")
        else:
            raise HTTPException(403, detail="Restaurant cannot set this order status")
    elif actor.role == "rider":
        if actor.id != order.rider_id:
            raise HTTPException(403, detail="Not your assigned order")
        if next_status == "PICKED_UP":
            if order.status != "READY":
                raise HTTPException(409, detail="Only a READY order can be picked up")
        elif next_status == "DELIVERED":
            if order.status != "PICKED_UP":
                raise HTTPException(409, detail="Only a picked-up order can be delivered")
        else:
            raise HTTPException(403, detail="Rider cannot set this order status")
    elif actor.role == "admin":
        allowed = {
            "PLACED": {"CANCELLED"},
            "ACCEPTED": {"READY", "CANCELLED"},
            "READY": {"PICKED_UP", "CANCELLED"},
            "PICKED_UP": {"DELIVERED"},
        }
        if next_status not in allowed.get(order.status, set()):
            raise HTTPException(409, detail=f"Cannot move {order.status} to {next_status}")
        if next_status == "ACCEPTED" and order.payment_status != "PAID":
            raise HTTPException(409, detail="Order can only be accepted after successful payment")
    else:
        raise HTTPException(403, detail="Role cannot update order")

    order.status = next_status
    db.add(Event(order_id=order.id, kind="order.status", payload={"status": next_status}))
    if next_status == "CANCELLED":
        await db.execute(
            update(Offer)
            .where(Offer.order_id == order.id, Offer.status == "PENDING")
            .values(status="CANCELLED")
        )
    await db.commit()

    if next_status == "READY":
        await enqueue_dispatch(order.id)
    elif next_status in ("DELIVERED", "CANCELLED"):
        # A completed/cancelled job releases rider capacity or an offer
        # reservation; retry the waiting pool.
        waiting_order_ids = (
            await db.scalars(
                select(Order.id)
                .where(Order.status == "READY", Order.rider_id.is_(None))
                .limit(100)
            )
        ).all()
        for waiting_order_id in waiting_order_ids:
            await enqueue_dispatch(waiting_order_id)
    await redis.publish(
        f"order:{order.id}",
        json.dumps({"type": "status", "status": next_status}),
    )
    return {"id": order.id, "status": order.status, "total": order.total}


@app.post("/api/riders/{rider_id}/location")
async def location(
    rider_id: str,
    body: LocationPing,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    if actor.role != "admin" and (actor.role != "rider" or actor.id != rider_id):
        raise HTTPException(403, detail="Not your rider")

    seen_key = f"rider:seen:{rider_id}"
    was_online = await redis.ttl(seen_key) > 0
    await redis.geoadd("riders:geo", [body.lng, body.lat, rider_id])
    await redis.set(
        seen_key,
        str(time.time()),
        ex=settings.location_ttl_seconds,
    )

    active_orders = (
        await db.scalars(
            select(Order).where(
                Order.rider_id == rider_id,
                Order.status.in_(["READY", "PICKED_UP"]),
            )
        )
    ).all()
    for order in active_orders:
        eta = _eta_minutes(body.lat, body.lng, order.drop_lat, order.drop_lng)
        await redis.publish(
            f"order:{order.id}",
            json.dumps(
                {
                    "type": "rider.location",
                    "rider_id": rider_id,
                    "lat": body.lat,
                    "lng": body.lng,
                    "eta_minutes": eta,
                }
            ),
        )

    # A newly online rider can trigger another attempt for orders that had no
    # eligible rider when the restaurant first marked them READY.
    if not was_online:
        waiting_order_ids = (
            await db.scalars(
                select(Order.id)
                .where(Order.status == "READY", Order.rider_id.is_(None))
                .limit(100)
            )
        ).all()
        for waiting_order_id in waiting_order_ids:
            await enqueue_dispatch(waiting_order_id)

    return {"ok": True, "rider_id": rider_id}


@app.get("/api/riders/{rider_id}/offers")
async def rider_offers(
    rider_id: str,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    if actor.role != "admin" and (actor.role != "rider" or actor.id != rider_id):
        raise HTTPException(403, detail="Not your rider")
    rows = (
        await db.scalars(
            select(Offer).where(
                Offer.rider_id == rider_id,
                Offer.status == "PENDING",
                Offer.expires_at > datetime.now(timezone.utc),
            )
        )
    ).all()
    return {"offers": [{"offer_id": row.id, "order_id": row.order_id} for row in rows]}


@app.post("/api/riders/{rider_id}/offers/{offer_id}/accept")
async def accept_offer(
    rider_id: str,
    offer_id: str,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    if actor.role != "admin" and (actor.role != "rider" or actor.id != rider_id):
        raise HTTPException(403, detail="Not your rider")

    # Read the order ID, then lock rows in the same order used by dispatch:
    # order first, rider second. The rider lock serializes capacity checks.
    offer_preview = await db.get(Offer, offer_id)
    if not offer_preview or offer_preview.rider_id != rider_id:
        raise HTTPException(409, detail="Offer expired or unavailable")

    order = await db.scalar(
        select(Order).where(Order.id == offer_preview.order_id).with_for_update()
    )
    rider = await db.scalar(
        select(Actor).where(Actor.id == rider_id).with_for_update()
    )
    offer = await db.scalar(
        select(Offer).where(Offer.id == offer_id).with_for_update()
    )

    if not rider or rider.role != "rider" or not rider.active:
        raise HTTPException(409, detail="Rider is unavailable")
    if not offer or offer.rider_id != rider_id or offer.status != "PENDING":
        raise HTTPException(409, detail="Offer expired or unavailable")
    if offer.expires_at <= datetime.now(timezone.utc):
        offer.status = "EXPIRED"
        await db.commit()
        raise HTTPException(409, detail="Offer expired")
    if not order or order.status != "READY" or order.rider_id:
        raise HTTPException(409, detail="Order already assigned or unavailable")
    if order.payment_status != "PAID":
        raise HTTPException(409, detail="Order payment is not confirmed")

    online_ttl = await redis.ttl(f"rider:seen:{rider_id}")
    if online_ttl <= 0:
        raise HTTPException(409, detail="Rider is offline")

    active_orders = (
        await db.scalars(
            select(Order.id).where(
                Order.rider_id == rider_id,
                Order.status.in_(["READY", "PICKED_UP"]),
            )
        )
    ).all()
    if len(active_orders) >= rider.capacity:
        raise HTTPException(409, detail="Rider capacity is full")

    order.rider_id = rider_id
    offer.status = "ACCEPTED"
    # Keep status READY: the next lifecycle transition is rider pickup.
    await db.execute(
        update(Offer)
        .where(
            Offer.order_id == order.id,
            Offer.id != offer.id,
            Offer.status == "PENDING",
        )
        .values(status="CANCELLED")
    )
    db.add(
        Event(
            order_id=order.id,
            kind="rider.assigned",
            payload={"rider_id": rider_id, "offer_id": offer.id},
        )
    )
    await db.commit()

    await redis.publish(
        f"order:{order.id}",
        json.dumps({"type": "assigned", "rider_id": rider_id}),
    )
    return {"accepted": True, "order_id": order.id, "rider_id": rider_id}


def _eta_minutes(start_lat: float, start_lng: float, end_lat: float, end_lng: float):
    speed = max(settings.eta_speed_kmh, 1.0)
    metres = distance_m(start_lat, start_lng, end_lat, end_lng)
    return max(1, round((metres / 1000) / speed * 60))


async def _order_snapshot(order: Order) -> dict:
    eta = None
    rider_location = None
    if order.rider_id:
        position = await redis.geopos("riders:geo", order.rider_id)
        if position and position[0]:
            lng, lat = float(position[0][0]), float(position[0][1])
            rider_location = {"lat": lat, "lng": lng}
            eta = _eta_minutes(lat, lng, order.drop_lat, order.drop_lng)
    return {
        "id": order.id,
        "status": order.status,
        "payment_status": order.payment_status,
        "rider_id": order.rider_id,
        "rider_location": rider_location,
        "eta_minutes": eta,
    }


@app.get("/api/orders/{order_id}")
async def get_order(
    order_id: str,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    order = await db.get(Order, order_id)
    if not order:
        raise HTTPException(404, detail="Order not found")
    if actor.role != "admin" and actor.id not in (
        order.customer_id,
        order.restaurant_id,
        order.rider_id,
    ):
        raise HTTPException(403, detail="Not your order")
    result = await _order_snapshot(order)
    result["total"] = order.total
    return result


@app.get("/api/orders/{order_id}/track")
async def track(
    order_id: str,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    order = await db.get(Order, order_id)
    if not order or (
        actor.role != "admin"
        and actor.id not in (order.customer_id, order.restaurant_id, order.rider_id)
    ):
        raise HTTPException(404, detail="Order not found")

    # Release the request-scoped DB connection before the long-lived stream.
    await db.close()

    async def event_stream():
        pubsub = redis.pubsub()
        await pubsub.subscribe(f"order:{order_id}")
        try:
            # Read a fresh snapshot after subscribing so an update is not lost
            # between the initial database read and opening the SSE stream.
            async with SessionLocal() as stream_db:
                current = await stream_db.get(Order, order_id)
                snapshot = await _order_snapshot(current) if current else None
            if snapshot:
                yield "event: snapshot\ndata: " + json.dumps(snapshot) + "\n\n"

            while True:
                message = await pubsub.get_message(
                    ignore_subscribe_messages=True,
                    timeout=15,
                )
                if message:
                    yield "data: " + message["data"] + "\n\n"
                else:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            raise
        finally:
            await pubsub.unsubscribe(f"order:{order_id}")
            await pubsub.aclose()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/payments/webhook")
async def payment_webhook(
    request: Request,
    x_signature: str = Header(alias="X-Signature"),
    db: AsyncSession = Depends(get_db),
):
    raw_body = await request.body()
    if not verify_webhook_signature(settings.webhook_secret, x_signature, raw_body):
        raise HTTPException(401, detail="Invalid or expired webhook signature")

    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(400, detail="Invalid JSON body")

    if not isinstance(payload, dict):
        raise HTTPException(400, detail="Webhook body must be a JSON object")
    event_id = payload.get("id")
    if not isinstance(event_id, str) or not event_id.strip() or len(event_id) > 255:
        raise HTTPException(400, detail="Missing or invalid event id")
    if payload.get("type") != "payment.succeeded":
        raise HTTPException(400, detail="Unsupported webhook event type")

    existing_event = await db.get(WebhookEvent, event_id)
    if existing_event:
        return {"received": True, "duplicate": True}

    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("order_id"), str):
        raise HTTPException(400, detail="Missing payment order_id")
    try:
        amount = Decimal(str(data.get("amount")))
    except (InvalidOperation, TypeError, ValueError):
        raise HTTPException(400, detail="Invalid payment amount")

    order = await db.scalar(
        select(Order).where(Order.id == data["order_id"]).with_for_update()
    )
    if not order:
        raise HTTPException(404, detail="Order not found")
    if amount != Decimal(str(order.total)):
        raise HTTPException(400, detail="Payment amount mismatch")
    if order.status == "CANCELLED":
        raise HTTPException(409, detail="Cannot pay a cancelled order")

    order.payment_status = "PAID"
    if order.status == "PLACED":
        order.status = "ACCEPTED"
    db.add(
        Event(
            order_id=order.id,
            kind="payment.succeeded",
            payload={"event_id": event_id, "amount": str(amount)},
        )
    )
    db.add(WebhookEvent(id=event_id))

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        if await db.get(WebhookEvent, event_id):
            return {"received": True, "duplicate": True}
        raise

    await redis.publish(
        f"order:{order.id}",
        json.dumps(
            {
                "type": "payment.succeeded",
                "status": order.status,
                "payment_status": order.payment_status,
            }
        ),
    )
    return {"received": True}


@app.post("/api/support/ask")
async def support_ask(
    body: AskRequest,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    # Deterministic support lookup: responses are based on the persisted order,
    # not invented by a language model. The order ID must be included in the query.
    order_ids = re.findall(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        body.question,
    )
    if not order_ids:
        return {
            "answer": "Please include your order ID so I can check the latest order details.",
            "source": "database",
        }

    order = await db.get(Order, order_ids[0])
    if not order:
        raise HTTPException(404, detail="Order not found")
    if actor.role != "admin" and actor.id not in (
        order.customer_id,
        order.restaurant_id,
        order.rider_id,
    ):
        raise HTTPException(403, detail="Not your order")

    reason, explanation = delay_classification(order.status, bool(order.rider_id))
    snapshot = await _order_snapshot(order)
    return {
        "answer": f"Your order is currently {order.status}. {explanation}",
        "order_id": order.id,
        "status": order.status,
        "payment_status": order.payment_status,
        "delay_reason": reason,
        "eta_minutes": snapshot["eta_minutes"],
        "source": "database",
    }


@app.post("/api/eval/actors")
async def eval_actors(
    body: ActorCounts,
    db: AsyncSession = Depends(get_db),
):
    if not settings.eval_enabled:
        raise HTTPException(404, detail="Not found")

    result = {"riders": [], "restaurants": [], "customers": []}
    for role, count in (
        ("rider", body.riders),
        ("restaurant", body.restaurants),
        ("customer", body.customers),
    ):
        for _ in range(count):
            actor = Actor(
                role=role,
                capacity=body.rider_capacity if role == "rider" else 1,
                lat=body.near.lat,
                lng=body.near.lng,
            )
            db.add(actor)
            await db.flush()
            actor_result = {"id": actor.id, "token": create_token(actor.id, role)}
            if role == "rider":
                actor_result["capacity"] = actor.capacity
            result[role + "s"].append(actor_result)

    await db.commit()
    return result
