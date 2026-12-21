from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrderCreate(StrictModel):
    restaurant_id: str = Field(min_length=1, max_length=64)
    total: float = Field(gt=0, le=1_000_000)
    pickup_lat: float = Field(ge=-90, le=90)
    pickup_lng: float = Field(ge=-180, le=180)
    drop_lat: float = Field(ge=-90, le=90)
    drop_lng: float = Field(ge=-180, le=180)


class StatusUpdate(StrictModel):
    status: Literal["CANCELLED", "READY", "PICKED_UP", "DELIVERED"]


class LocationPing(StrictModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class AskRequest(StrictModel):
    question: str = Field(min_length=1, max_length=2000)


class GeoPoint(StrictModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class ActorCounts(StrictModel):
    riders: int = Field(ge=0, le=500)
    restaurants: int = Field(ge=0, le=100)
    customers: int = Field(ge=0, le=1000)
    near: GeoPoint
    rider_capacity: int = Field(default=2, ge=1, le=10)
