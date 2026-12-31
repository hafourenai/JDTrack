import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)


@dataclass(frozen=True)
class Settings:
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    database_url: str = os.getenv("DATABASE_URL", "postgresql://transit:transit@localhost:5432/transit")
    static_dir: Path = Path(os.getenv("STATIC_DIR", "data/static"))
    daily_quota: int = int(os.getenv("TOMTOM_DAILY_CAP", os.getenv("TRAFFIC_DAILY_QUOTA", "2200")))
    tomtom_daily_cap: int = int(os.getenv("TOMTOM_DAILY_CAP", os.getenv("TRAFFIC_DAILY_QUOTA", "2200")))
    max_connections: int = int(os.getenv("WS_MAX_CONNECTIONS", "100"))
    # Normal services never show generated/unreviewed schedules; local tests may opt out.
    require_trusted_schedules: bool = True
    tomtom_key: str = os.getenv("TOMTOM_API_KEY", "")
    cors_origins: str = field(
        default_factory=lambda: os.getenv("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
    )
    cors_origin_regex: str = field(default_factory=lambda: os.getenv("CORS_ORIGIN_REGEX", ""))
    cctv_registry_path: Path = field(
        default_factory=lambda: Path(os.getenv("CCTV_REGISTRY_PATH", "data/cctv_registry.json"))
    )
    cctv_health_interval_sec: int = field(
        default_factory=lambda: int(os.getenv("CCTV_HEALTH_INTERVAL_SEC", "180"))
    )
    cctv_mock_mode: bool = field(
        default_factory=lambda: os.getenv("CCTV_MOCK_MODE", "0") == "1"
    )
    cctv_curated_only: bool = field(default_factory=lambda: os.getenv("CCTV_CURATED_ONLY", "1") == "1")
    depok_featured_camera_ids: str = field(default_factory=lambda: os.getenv("DEPOK_FEATURED_CAMERA_IDS", ""))
    sim_time_start_wib: str = field(
        default_factory=lambda: os.getenv("SIM_TIME_START_WIB", "").strip()
    )
    sim_time_scale: float = field(
        default_factory=lambda: float(os.getenv("SIM_TIME_SCALE", "1.0") or "1.0")
    )
