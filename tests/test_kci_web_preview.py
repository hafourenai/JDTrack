from datetime import datetime

from fastapi.testclient import TestClient

from backend.workers.transit_simulator import WIB
from scripts.kci_web_preview import create_preview_app


def test_preview_uses_real_protocol_and_local_estimated_states():
    day = datetime(2026, 12, 31, 10, 31, tzinfo=WIB)
    data = {
        "routes": [{"route_id": "KRL:BOGOR", "mode_category": "rail", "schedule_provenance": "synthetic_estimate"}],
        "stops": [{"stop_id": "A", "name": "A"}, {"stop_id": "B", "name": "B"}],
        "patterns": [{"pattern_id": "p", "route_id": "KRL:BOGOR", "coords": [[106.8,-6.2],[106.81,-6.2]],
                      "cum_dist_m": [0,1100], "stops": [{"stop_id":"A","stop_dist_m":0},{"stop_id":"B","stop_dist_m":1100}]}],
        "trips": [{"trip_id":"123", "route_id":"KRL:BOGOR","pattern_id":"p","service_mask":1<<day.weekday(),
                   "start_sec":37800,"end_sec":38100,"train_number":"123"}],
        "stop_times": [{"trip_id":"123","stop_seq":0,"arrival_sec":37800,"departure_sec":37800},
                       {"trip_id":"123","stop_seq":1,"arrival_sec":38100,"departure_sec":38100}],
        "corridor_map": [],
    }
    with TestClient(create_preview_app(data, day)) as client:
        meta = client.get("/api/meta").json()
        assert meta["preview"] and meta["active_vehicles"] == 1 and not meta["connected"]
        patterns = client.get("/api/static/patterns-"+meta["static_version"]+".json").json()
        assert patterns["patterns"][0]["pattern_id"] == "p"
        with client.websocket_connect("/api/live") as ws:
            assert ws.receive_json()["type"] == "hello"
            assert ws.receive_json()["type"] == "feed"
            ws.send_json({"type":"view","bbox":[106.7,-6.3,106.9,-6.1],"zoom":12})
            msg = ws.receive_json()
            if msg["type"] == "feed":
                msg = ws.receive_json()
            assert msg["type"] == "snap"
            assert msg["vehicles"][0]["source"] == "schedule_sim"
            assert msg["vehicles"][0]["is_estimated"] is True
            assert msg["vehicles"][0]["train_number"] == "123"
