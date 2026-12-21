import pytest


def test_project_layout():
    # Runtime dependencies are installed from requirements.txt in the project
    # environment. Skip the import smoke test in minimal tooling containers.
    pytest.importorskip("asyncpg")
    pytest.importorskip("redis")
    pytest.importorskip("jose")

    from app.main import app

    assert app.title == "Tomato Live API"
    paths = {route.path for route in app.routes}
    assert "/api/orders" in paths
    assert "/api/orders/{order_id}/track" in paths
    assert "/api/payments/webhook" in paths
    assert "/api/eval/actors" in paths
