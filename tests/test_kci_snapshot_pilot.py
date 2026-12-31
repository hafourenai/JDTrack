from dataclasses import replace
import pytest

from backend.workers.transit_simulator import ActiveTrip, PatternData, motion_details, progress_for_dist
from scripts.kci_snapshot_pilot import MAX_ESTIMATED_SPEED_MPS, estimate_arrivals, service_seconds


def test_tight_interval_preserves_anchors_and_caps_visual_speed():
    pattern = PatternData("tight", [(106, -6), (106.01, -6)], [0, 873],
                          [0, 873], [], ["A", "B"], MAX_ESTIMATED_SPEED_MPS)
    trip = ActiveTrip("v", "rail", pattern, 0, [0, 30], [0, 30], 0, 30)
    uncapped = replace(trip, pattern=replace(pattern, max_estimated_speed_mps=None))
    uncapped.progress_sec = 15
    assert motion_details(uncapped).speed_mps * 3.6 > 120
    for i in range(31):
        trip.progress_sec = i
        motion = motion_details(trip)
        assert motion.speed_mps <= MAX_ESTIMATED_SPEED_MPS + 1e-8
        if 0 < i < 30:
            assert progress_for_dist(trip, motion.dist_m) == pytest.approx(i, abs=0.001)
    assert motion_details(trip).dist_m == 873
    assert motion_details(trip).speed_mps == 0


def test_inferred_dwell_preserves_departure_and_reserves_running_time():
    stamps = [0, 120, 150, 250]
    arrivals = estimate_arrivals(stamps, [0, 2000, 2873, 4200])
    assert arrivals == [0, 100, 150, 250]
    with pytest.raises(ValueError, match="speed envelope"):
        estimate_arrivals([0, 10], [0, 500])


def test_midnight_rollover_keeps_schedule_order():
    assert service_seconds([{"time_est": "23:58:00"}, {"time_est": "00:03:00"},
                            {"time_est": "00:05:00"}]) == [86280, 86580, 86700]
    with pytest.raises(ValueError, match="non-increasing"):
        service_seconds([{"time_est": "10:01:00"}, {"time_est": "10:00:00"}])
