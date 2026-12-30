from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from backend.geometry import build_cumulative_distances, haversine_m, offset_polyline_m
from backend.workers.transit_simulator import (
    ActiveTrip,
    PatternData,
    ScheduleIndex,
    motion_details,
    step_trip,
    trapezoid_profile,
)
from scripts.build_static_transit import seed_jabodetabek
from scripts.import_timetable import build_timetable_dataset

WIB = ZoneInfo("Asia/Jakarta")
TEMPLATES = Path("data/templates")


def test_trapezoid_s_curve_profile() -> None:
    p_start, w_start = trapezoid_profile(0.0, 180.0)
    p_accel, w_accel = trapezoid_profile(0.05, 180.0)
    p_mid, w_mid = trapezoid_profile(0.5, 180.0)
    p_decel, w_decel = trapezoid_profile(0.95, 180.0)
    p_end, w_end = trapezoid_profile(1.0, 180.0)

    assert p_start == 0.0 and w_start == 0.0
    assert p_end == 1.0 and w_end == 0.0
    assert 0.0 < p_accel < p_mid < p_decel < 1.0
    assert w_accel < w_mid and w_decel < w_mid
    assert w_mid > 1.0  # cruise speed exceeds average speed due to accel/decel ramps
    assert p_mid == pytest.approx(0.5, abs=1e-6)
    assert p_accel == pytest.approx(1.0 - p_decel, abs=1e-6)


def test_stopped_at_in_transit_eta_and_metadata() -> None:
    coords = [(106.8172, -6.4049), (106.8217, -6.3911)]
    cum = build_cumulative_distances(coords)
    pattern = PatternData("KRL_BGR:p0", coords, cum, [0.0, cum[-1]], [], ["Depok", "Depok Baru"])

    service_day = datetime(2026, 12, 19, 7, 0, tzinfo=WIB).date()
    t0 = 7 * 3600  # 07:00:00 WIB
    trip = ActiveTrip(
        "2026-12-19:KA1192",
        "KRL_BGR",
        pattern,
        0.0,
        arrivals=[t0, t0 + 180],       # arrive 07:00:00, 07:03:00
        departures=[t0 + 25, t0 + 180], # dwell 25s at Depok
        start_sec=t0,
        end_sec=t0 + 180,
        progress_sec=10.0,  # 07:00:10 -> dwelling at Depok
        last_at=datetime(2026, 12, 19, 7, 0, 10, tzinfo=WIB),
        mode_category="rail",
        train_number="1192",
        headsign="Jakarta Kota",
        car_count=8,
        car_length_m=20.0,
        service_day=service_day,
    )

    s_dwell = step_trip(trip, datetime(2026, 12, 19, 7, 0, 10, tzinfo=WIB), {})
    assert s_dwell is not None
    assert s_dwell.is_estimated and s_dwell.telemetry_status == "schedule_estimated"
    assert s_dwell.schedule_provenance == "synthetic_estimate"
    assert s_dwell.status == "STOPPED_AT"
    assert s_dwell.speed_mps == 0.0
    assert s_dwell.prev_stop_name == "Depok"
    assert s_dwell.next_stop_name == "Depok Baru"
    assert s_dwell.next_arrival_sec == t0 + 180
    assert s_dwell.eta_next_stop_sec == 170
    assert s_dwell.train_number == "1192"
    assert s_dwell.headsign == "Jakarta Kota"
    assert s_dwell.car_count == 8
    assert s_dwell.mode_category == "rail"
    assert s_dwell.dist_m == 0.0

    # Move smoothly into mid-segment (07:01:40 -> IN_TRANSIT)
    s_mid = step_trip(trip, datetime(2026, 12, 19, 7, 1, 40, tzinfo=WIB), {})
    assert s_mid is not None
    assert s_mid.status == "IN_TRANSIT"
    assert s_mid.speed_mps > 0.0
    assert 0.0 < s_mid.dist_m < cum[-1]
    assert s_mid.eta_next_stop_sec == 80

    # Verify arrival deceleration near 07:02:55
    s_near = step_trip(trip, datetime(2026, 12, 19, 7, 2, 55, tzinfo=WIB), {})
    assert s_near is not None
    assert s_near.status == "IN_TRANSIT"
    assert s_near.speed_mps < s_mid.speed_mps
    assert s_near.eta_next_stop_sec == 5

    # Exact terminal stop (07:03:00 -> STOPPED_AT Depok Baru)
    m_end = motion_details(
        ActiveTrip(
            "end",
            "KRL_BGR",
            pattern,
            0.0,
            arrivals=[t0, t0 + 180],
            departures=[t0 + 25, t0 + 180],
            start_sec=t0,
            end_sec=t0 + 180,
            progress_sec=180.0,
        )
    )
    assert m_end.status == "STOPPED_AT"
    assert m_end.speed_mps == 0.0
    assert m_end.prev_stop_name == "Depok Baru"
    assert m_end.next_stop_name is None
    assert m_end.dist_m == pytest.approx(cum[-1])


def test_parallel_track_offset_about_5m() -> None:
    base = [(106.8200, -6.2000), (106.8200, -6.1800)]
    fwd = offset_polyline_m(base, 2.5)
    rev = offset_polyline_m(list(reversed(base)), 2.5)
    separation_m = haversine_m(fwd[0], rev[-1])
    assert 4.5 <= separation_m <= 5.5


def test_enriched_seed_contains_krl_mrt_and_buses() -> None:
    data = seed_jabodetabek()
    route_ids = {r["route_id"] for r in data["routes"]}
    assert "KRL_BGR" in route_ids
    assert "MRT_NS" in route_ids
    assert {"TJ_1", "TJ_2", "TJ_4C", "TJ_5M", "FD_D11"}.issubset(route_ids)

    krl_trips = [t for t in data["trips"] if t["route_id"] == "KRL_BGR"]
    krl_numbers = [t["train_number"] for t in krl_trips]
    assert len(krl_numbers) == len(set(krl_numbers))
    assert "1192" in krl_numbers
    assert "1507" in krl_numbers
    assert all(t["car_count"] == 8 for t in krl_trips)

    mrt_trips = [t for t in data["trips"] if t["route_id"] == "MRT_NS"]
    assert {t["pattern_id"] for t in mrt_trips} == {"MRT_NS:p0", "MRT_NS:p1"}
    assert all(t["car_count"] == 6 for t in mrt_trips)

    bus_trips = [t for t in data["trips"] if t["route_id"].startswith(("TJ_", "FD_"))]
    assert bus_trips and all(t["car_count"] == 1 for t in bus_trips)

    # Confirm ScheduleIndex resolves station names & KA numbers
    index = ScheduleIndex(data)
    due_trips = index.due(datetime(2026, 12, 19, 7, 10, tzinfo=WIB))
    krl_1192 = [t for t in due_trips if t.train_number == "1192"]
    assert len(krl_1192) == 1
    assert all(t.schedule is index.schedule_by_route[t.route_id] for t in due_trips)
    assert all("schedule_provenance" not in row for key in ("trips", "stop_times") for row in data[key])
    assert "Depok" in krl_1192[0].pattern.stop_names
    assert "Jakarta Kota" in krl_1192[0].pattern.stop_names


def test_import_timetable_template_and_monotonic_validation(tmp_path: Path) -> None:
    data = build_timetable_dataset(
        TEMPLATES / "track.geojson",
        TEMPLATES / "stops.csv",
        TEMPLATES / "timetable.csv",
    )
    assert len(data["routes"]) == 1
    assert len(data["patterns"]) == 2
    assert {t["train_number"] for t in data["trips"]} == {"1192", "1507"}
    assert all(p["cum_dist_m"][-1] > 0 for p in data["patterns"])

    # Create a non-monotonic timetable CSV -> must raise ValueError
    bad_csv = tmp_path / "bad_timetable.csv"
    bad_csv.write_text(
        "train_number,headsign,direction_id,service_mask,stop_id,arrival_hhmmss,departure_hhmmss,car_count\n"
        "9999,Jakarta Kota,0,127,DPK,07:10:00,07:10:25,8\n"
        "9999,Jakarta Kota,0,127,DPB,07:05:00,07:05:25,8\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Non-monotonic"):
        build_timetable_dataset(
            TEMPLATES / "track.geojson",
            TEMPLATES / "stops.csv",
            bad_csv,
        )
