from datetime import datetime
import pytest

from backend.workers.transit_simulator import ScheduleIndex, WIB, step_trip
from scripts.build_kci_overlay import build_overlay
from test_kci_overlay import DAY, fixture


def test_kci_snapshot_never_asserts_formation_count():
    base, source = fixture()
    overlay, _ = build_overlay(base, source, DAY, "a" * 64)
    kci = next(t for t in overlay["trips"] if t["trip_id"].startswith("kci:"))
    assert "car_count" not in kci
    assert kci.get("car_count_verified") is False

    # Existing deployed overlays used a hardcoded count. Their hash and schema
    # stay compatible, but the legacy value must not authorize visible coaches.
    kci["car_count"] = 10
    now = datetime(2026, 12, 31, 10, 31, tzinfo=WIB)
    trip = next(t for t in ScheduleIndex(overlay).due(now) if t.route_id == "KRL:BOGOR")
    state = step_trip(trip, now, {})
    assert state.car_count_verified is False
    assert state.car_count == 10


@pytest.mark.parametrize("count", [8, 10, 12])
def test_formation_evidence_reaches_vehicle_state(count):
    base, _ = fixture()
    base["trips"][0].update(car_count=count, car_count_verified=True)
    now = datetime(2026, 12, 31, 10, 31, tzinfo=WIB)
    trip = next(t for t in ScheduleIndex(base).due(now) if t.route_id == "KRL:BOGOR")
    state = step_trip(trip, now, {})
    assert state.car_count == count
    assert state.car_count_verified is True
