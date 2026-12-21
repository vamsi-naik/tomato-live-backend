import pytest
from pydantic import ValidationError

from app.schemas import ActorCounts, OrderCreate, StatusUpdate


def test_actor_counts_validates_nested_coordinates():
    actors = ActorCounts.model_validate(
        {
            "riders": 3,
            "restaurants": 2,
            "customers": 3,
            "near": {"lat": 12.97, "lng": 77.59},
            "rider_capacity": 2,
        }
    )
    assert actors.near.lat == 12.97
    assert actors.near.lng == 77.59


def test_actor_counts_rejects_missing_coordinate_fields():
    with pytest.raises(ValidationError):
        ActorCounts.model_validate(
            {
                "riders": 3,
                "restaurants": 2,
                "customers": 3,
                "near": {"additionalProp1": {}},
                "rider_capacity": 2,
            }
        )


def test_order_and_status_validation():
    order = OrderCreate(
        restaurant_id="restaurant-1",
        total=100,
        pickup_lat=12.9,
        pickup_lng=77.5,
        drop_lat=12.8,
        drop_lng=77.6,
    )
    assert order.total == 100
    with pytest.raises(ValidationError):
        StatusUpdate(status="ACCEPTED")
