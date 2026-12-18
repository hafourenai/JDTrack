from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Source = Literal["schedule_traffic_sim", "schedule_sim", "live_gps", "crowd"]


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


class ViewMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    type: Literal["view"]
    bbox: tuple[float, float, float, float]
    zoom: float = Field(ge=0, le=24)
