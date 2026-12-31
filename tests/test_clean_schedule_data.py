import json

import pytest

from scripts.build_static_transit import write_snapshots
from scripts.clean_schedule_data import clean_static, rejected_trip_ids
from backend.workers.transit_simulator import load_snapshots


def fixture():
    return {
        "routes": [
            {"route_id": "old"},
            {"route_id": "verified", "schedule_provenance": "verified_official",
             "source_label": "Operator", "source_url": "https://example.com",
             "source_sha256": "a"*64, "source_retrieved_at": "2026-12-31",
             "source_effective_from": "2026-12-31", "source_effective_until": "2027-01-31"},
        ],
        "stops": [{"stop_id": "s"}], "patterns": [{"pattern_id": "p"}],
        "trips": [{"trip_id": "t1", "route_id": "old"},
                  {"trip_id": "t2", "route_id": "verified"}],
        "stop_times": [{"trip_id": "t1"}, {"trip_id": "t2"}],
        "corridors": [{"corridor_id": "c"}], "corridor_map": [],
    }


def test_static_cleanup_preserves_geometry_and_verified_trips(tmp_path):
    src, out = tmp_path / "old", tmp_path / "new"
    data = fixture()
    assert rejected_trip_ids(data["routes"], data["trips"]) == ["t1"]
    write_snapshots(data, src, compress_brotli=False)
    report = clean_static(src, out)
    assert report["removed_trips"] == report["removed_stop_times"] == 1
    assert report["remaining_trips"] == 1
    restored = load_snapshots(str(out))
    for key in ("routes", "stops", "patterns", "corridors", "corridor_map"):
        assert restored[key] == data[key]
    assert restored["trips"] == [data["trips"][1]]
    assert restored["stop_times"] == [data["stop_times"][1]]
    assert load_snapshots(str(src)) == data
    assert json.loads((out / "manifest.json").read_text())["schedule_audit"] == "trusted_only"
    with pytest.raises(ValueError):
        clean_static(src, out)


def test_clean_core_only_vps_seed(tmp_path):
    src, out = tmp_path / "old", tmp_path / "new"
    write_snapshots(fixture(), src, compress_brotli=False)
    manifest = json.loads((src / "manifest.json").read_text())
    (src / manifest["files"]["rest"]).unlink()
    report = clean_static(src, out)
    assert not report["input_has_rest"]
    assert load_snapshots(str(out))["trips"] == []
