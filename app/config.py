from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "postgresql+asyncpg://tomato:tomato@localhost:5432/tomato"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = "change-me-in-production"
    webhook_secret: str = "whsec_aiopen_r2_test"
    eval_enabled: bool = False
    offer_ttl_seconds: int = 30
    location_ttl_seconds: int = 60
    eta_speed_kmh: float = 25.0
    dispatch_workers: int = 8
    dispatch_search_radius_km: float = 50.0
    dispatch_candidate_limit: int = 500

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
