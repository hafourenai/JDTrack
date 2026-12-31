import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.openkrl import DATA_PATH, create_openkrl_router
from scripts.build_openkrl_bundle import canonical, service_seconds


def test_bundle_integrity_and_aliases():
    bundle = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    assert {line: len(stations) for line, stations in bundle["lines"].items()} == {
        "bogor": 27, "cikarang": 21, "rangkasbitung": 19, "tangerang": 11}
    assert bundle["metadata"]["captures"] == {
        "weekday": "2026-10-12", "saturday": None, "sunday": "2026-10-11"}
    for line, local, upstream in (("cikarang", "MTM", "TLM"), ("cikarang", "BNC", "SUDB"),
                                  ("rangkasbitung", "CCY", "CC"), ("tangerang", "TTI", "THI")):
        assert bundle["lines"][line][local]["openkrl_station_id"] == upstream
    assert bundle["lines"]["cikarang"]["KAT"]["openkrl_station_id"] is None
    for line, stations in bundle["lines"].items():
        for station in stations.values():
            assert "saturday" not in station["departures"]
            for rows in station["departures"].values():
                assert rows == sorted(rows, key=lambda r: (r["service_seconds"], r["train_id"]))
                assert all(row["line"] == line and canonical(row["dest"]) != canonical(station["name"])
                           and canonical(row["route"].split("-")[-1]) == canonical(row["dest"])
                           for row in rows)
    assert len(bundle["lines"]["bogor"]["NMO"]["departures"]["weekday"]) == 16
    assert len(bundle["lines"]["bogor"]["NMO"]["departures"]["sunday"]) == 16


def test_service_day_midnight_rollover():
    assert service_seconds("23:59:00") < service_seconds("00:02:00")
    assert service_seconds("00:02:00") == 86520


def test_endpoint_normalization_rejection_and_no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("network must not be used")

    monkeypatch.setattr("httpx.AsyncClient", forbidden)
    app = FastAPI()
    app.include_router(create_openkrl_router())
    with TestClient(app) as client:
        result = client.get("/api/openkrl/%20BOGOR%20/%20nmo%20")
        assert result.status_code == 200
        assert result.json()["station"] == "NMO"
        assert result.json()["openkrl_station_id"] == "NMO"
        assert result.json()["available_day_types"] == ["weekday", "sunday"]
        assert client.get("/api/openkrl/cikarang/KAT").json()["openkrl_station_id"] is None
        for path in ("unknown/BOO", "bogor/UNKNOWN", "bogor/..%2FBOO"):
            assert client.get("/api/openkrl/" + path).status_code == 404



def test_date_snapshot_board_overrides_only_selected_line(tmp_path):
    version = "a" * 16
    filename = f"kci_departures-{version}.json"
    (tmp_path / "manifest.json").write_text(json.dumps({"version": version, "files": {"kci_departures": filename}}))
    (tmp_path / filename).write_text(json.dumps({
        "source": "kci_snapshot", "capture_date": "2026-12-31", "partial": True,
        "lines": {"bogor": {"NMO": [{"time": "10:30:00", "service_seconds": 37800,
                                    "train_id": "123", "dest": "Jakarta Kota", "route": "bogor"}]}}}))
    app = FastAPI()
    app.include_router(create_openkrl_router(tmp_path))
    with TestClient(app) as client:
        data = client.get("/api/openkrl/bogor/NMO").json()
        assert data["metadata"]["source"] == "kci_snapshot"
        assert data["metadata"]["capture_date"] == "2026-12-31"
        assert data["metadata"]["partial"] and data["metadata"]["station_observed"]
        assert data["available_day_types"] == ["weekday"]
        assert data["departures"]["weekday"][0]["train_id"] == "123"
        assert data["departures"]["saturday"] == []
        missing = client.get("/api/openkrl/bogor/BOO").json()
        assert not missing["metadata"]["station_observed"]
        assert missing["departures"]["weekday"] == []
        assert client.get("/api/openkrl/bogor/INVALID").status_code == 404
        archive = client.get("/api/openkrl/cikarang/KAT").json()
        assert archive["openkrl_station_id"] is None
        assert archive["metadata"]["captures"]["weekday"] == "2026-10-12"
