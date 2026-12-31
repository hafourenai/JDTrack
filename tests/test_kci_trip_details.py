from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.openkrl import create_openkrl_router
from scripts.build_static_transit import write_snapshots


def test_kci_trip_details_preserve_source_anchors_and_inferred_times(tmp_path):
    day = "2026-12-31"
    trip_id = f"kci:{day}:D1/10005"
    route = {
        "route_id": "KRL:BOGOR",
        "schedule_provenance": "kci_snapshot_unverified",
        "source_label": "KCI snapshot",
        "source_url": "https://www.kci.id/",
        "source_sha256": "0" * 64,
        "source_retrieved_at": day,
        "source_effective_from": day,
        "source_effective_until": day,
    }
    stops = [{"stop_id": f"KRL:{i}", "name": name}
             for i, name in enumerate(["Manggarai", "Tebet", "Cawang"])]
    data = {
        "routes": [route], "stops": stops,
        "patterns": [{"route_id": route["route_id"], "pattern_id": "p", "stops": [
            {"stop_seq": i, "stop_id": stop["stop_id"]} for i, stop in enumerate(stops)
        ]}],
        "trips": [{"trip_id": trip_id, "route_id": route["route_id"], "pattern_id": "p",
                   "train_number": "D1/10005", "service_date": day},
                  {"trip_id": "old", "route_id": route["route_id"], "pattern_id": "p",
                   "train_number": "old"}],
        "stop_times": [{"trip_id": trip_id, "stop_seq": i, "arrival_sec": arr, "departure_sec": dep}
                       for i, (arr, dep) in enumerate([(86100, 86100), (86440, 86460), (86580, 86580)])],
        "corridors": [], "corridor_map": [], "schedule_audit": "trusted_only",
        "kci_departures": {"source": "kci_snapshot", "capture_date": day, "partial": True, "lines": {}},
    }
    write_snapshots(data, tmp_path, compress_brotli=False)
    app = FastAPI()
    app.include_router(create_openkrl_router(tmp_path, allow_archived=False))
    with TestClient(app) as client:
        response = client.get("/api/kci/trip", params={"vehicle_id": f"{day}:{trip_id}"})
        assert response.status_code == 200
        details = response.json()
        assert (details["origin"], details["destination"]) == ("Manggarai", "Cawang")
        assert details["train_number"] == "D1/10005" and details["capture_date"] == day
        assert [s["source_seconds"] for s in details["stops"]] == [86100, 86460, 86580]
        assert [s["estimated_arrival_seconds"] for s in details["stops"]] == [None, 86440, None]
        assert client.get("/api/kci/trip", params={"vehicle_id": f"2027-01-01:{trip_id}"}).status_code == 404
        assert client.get("/api/kci/trip", params={"vehicle_id": f"{day}:old"}).status_code == 404
    data["schedule_audit"] = "unreviewed"
    write_snapshots(data, tmp_path, compress_brotli=False)
    app = FastAPI()
    app.include_router(create_openkrl_router(tmp_path, allow_archived=False))
    with TestClient(app) as client:
        assert client.get("/api/kci/trip", params={"vehicle_id": f"{day}:{trip_id}"}).status_code == 404
