import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)


@dataclass(frozen=True)
class Settings:
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    database_url: str = os.getenv("DATABASE_URL", "postgresql://transit:transit@localhost:5432/transit")
    static_dir: Path = Path(os.getenv("STATIC_DIR", "data/static"))
    daily_quota: int = int(os.getenv("TRAFFIC_DAILY_QUOTA", "1400"))
    max_connections: int = int(os.getenv("WS_MAX_CONNECTIONS", "100"))
    tomtom_key: str = os.getenv("TOMTOM_API_KEY", "")
