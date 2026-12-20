from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Source = Literal["schedule_traffic_sim", "schedule_sim", "live_gps", "crowd"]
ModeCategory = Literal["rail", "brt", "mixed"]
VehicleStatus = Literal["STOPPED_AT", "IN_TRANSIT"]

SOURCE_RANK: dict[Source, int] = {
    "schedule_sim": 1,
    "schedule_traffic_sim": 2,
    "crowd": 3,
    "live_gps": 4,
}
SOURCE_TTL_SEC: dict[Source, int] = {
    "schedule_sim": 30,
    "schedule_traffic_sim": 30,
    "crowd": 60,
    "live_gps": 60,
}


class VehicleState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vehicle_id: str
    route_id: str
    pattern_id: str
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    bearing: float = Field(ge=0, lt=360)
    speed_mps: float = Field(ge=0)
    delay_sec: float = Field(ge=-120, le=2700)
    source: Source
    confidence: float = Field(ge=0, le=1)
    grid: str
    updated_at: datetime
    # Enriched timetable & articulated rail fields (defaults preserve backward compatibility)
    mode_category: ModeCategory = "mixed"
    train_number: str | None = None
    headsign: str | None = None
    car_count: int = Field(default=1, ge=1, le=20)
    car_length_m: float = Field(default=20.0, gt=0, le=100)
    dist_m: float = Field(default=0.0, ge=0)
    status: VehicleStatus = "IN_TRANSIT"
    prev_stop_name: str | None = None
    next_stop_name: str | None = None
    next_arrival_sec: int | None = None
    eta_next_stop_sec: int | None = None


class ViewMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    type: Literal["view"]
    bbox: tuple[float, float, float, float]
    zoom: float = Field(ge=0, le=24)
