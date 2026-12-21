import json

from redis.asyncio import Redis

from app.config import settings


redis = Redis.from_url(settings.redis_url, decode_responses=True)


async def enqueue_dispatch(order_id: str) -> None:
    await redis.rpush("dispatch:queue", json.dumps({"order_id": order_id}))
