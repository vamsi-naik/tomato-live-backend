import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, JSON, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def uid() -> str:
    return str(uuid.uuid4())


def now() -> datetime:
    return datetime.now(timezone.utc)


class Role(str, enum.Enum):
    customer = "customer"
    restaurant = "restaurant"
    rider = "rider"
    admin = "admin"


class OrderStatus(str, enum.Enum):
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    READY = "READY"
    PICKED_UP = "PICKED_UP"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class Actor(Base):
    __tablename__ = "actors"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    role: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(String(120), default="Test actor")
    password_hash: Mapped[str] = mapped_column(String(255), default="")
    capacity: Mapped[int] = mapped_column(Integer, default=2)
    lat: Mapped[float] = mapped_column(Float, default=12.9716)
    lng: Mapped[float] = mapped_column(Float, default=77.5946)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    customer_id: Mapped[str] = mapped_column(ForeignKey("actors.id"), index=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("actors.id"), index=True)
    rider_id: Mapped[str | None] = mapped_column(ForeignKey("actors.id"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default=OrderStatus.PLACED.value, index=True)
    total: Mapped[float] = mapped_column(Float)
    payment_status: Mapped[str] = mapped_column(String(20), default="PENDING")
    pickup_lat: Mapped[float] = mapped_column(Float, default=12.9716)
    pickup_lng: Mapped[float] = mapped_column(Float, default=77.5946)
    drop_lat: Mapped[float] = mapped_column(Float, default=12.9716)
    drop_lng: Mapped[float] = mapped_column(Float, default=77.5946)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, onupdate=now
    )


class Idempotency(Base):
    __tablename__ = "idempotency_keys"

    # The API prefixes the caller ID to the supplied key to avoid cross-user collisions.
    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"))


class Offer(Base):
    __tablename__ = "offers"
    # A single live offer per order prevents duplicate active invitations even
    # if multiple queue workers process the same order concurrently.
    __table_args__ = (
        Index(
            "uq_offers_one_pending_per_order",
            "order_id",
            unique=True,
            postgresql_where=text("status = 'PENDING'"),
            sqlite_where=text("status = 'PENDING'"),
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    rider_id: Mapped[str] = mapped_column(ForeignKey("actors.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WebhookEvent(Base):
    __tablename__ = "webhook_events"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Event(Base):
    __tablename__ = "events"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    kind: Mapped[str] = mapped_column(String(50))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
