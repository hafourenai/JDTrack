from datetime import date, datetime, timedelta

from backend.api.main import create_app
from backend.cctv_registry import CctvRegistry
from backend.config import Settings
from backend.models import VehicleState
from backend.schedule import audited_schedule_data, trusted_vehicle_state
from backend.store import MemoryStore
from backend.workers.transit_simulator import ScheduleIndex, WIB
from fastapi.testclient import TestClient


def state(vid, kind, source="schedule_sim", day="2026-12-31"):
    return VehicleState(vehicle_id=vid, route_id="KRL:BOGOR", pattern_id="p",
                        lat=-6.2, lon=106.81, bearing=90, speed_mps=5, delay_sec=0,
                        source=source, confidence=.35, grid="g", updated_at=datetime(2026,12,31,10,30,tzinfo=WIB),
                        schedule_provenance=kind,schedule_source_label="KCI",
                        schedule_effective_from=day,schedule_effective_until=day)


def test_public_feed_quarantines_unaudited_cached_states():
    store=MemoryStore()
    valid=state("2026-12-31:kci:2026-12-31:123","kci_snapshot_unverified")
    rejected=state("2026-12-31:old","synthetic_estimate")
    wrong=state("2027-01-07:kci:2026-12-31:123","kci_snapshot_unverified")
    gps=state("gps","synthetic_estimate","live_gps")
    store.flush([valid,rejected,wrong,gps])
    app=create_app(store,Settings(cctv_mock_mode=True),cctv_registry=CctvRegistry(providers={},cameras={}))
    with TestClient(app) as client:
        meta=client.get("/api/meta").json()
        assert meta["active_vehicles"]==2
        assert meta["counts_by_source"]=={"schedule_sim":1,"live_gps":1}
        with client.websocket_connect("/api/live") as ws:
            assert ws.receive_json()["type"]=="hello"
            assert ws.receive_json()["active_vehicles"]==2
            ws.send_json({"type":"view","bbox":[106.7,-6.3,106.9,-6.1],"zoom":12})
            msg=ws.receive_json()
            assert {v["vehicle_id"] for v in msg["vehicles"]}=={valid.vehicle_id,gps.vehicle_id}
        old=client.get("/api/openkrl/bogor/BOO").json()
        assert old["metadata"]["source"]=="unavailable"
        assert all(not rows for rows in old["departures"].values())
