from __future__ import annotations

import io
from datetime import date, datetime, timedelta
from pathlib import Path
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pytest

from backend.geometry import build_cumulative_distances, locate_stops_along_pattern
from backend.models import SOURCE_RANK, VehicleState
from backend.store import MemoryStore, grid_key
from backend.workers.traffic_poller import HistoricalMockProvider, poll_once
from backend.workers.transit_simulator import ScheduleIndex, flush_to_redis, step_trip
from scripts.build_jabodetabek import build_jabodetabek_30_corridors, build_unified_dataset
from scripts.build_static_transit import read_gtfs

WIB = ZoneInfo("Asia/Jakarta")


def _build_tj_gtfs_zip(path: Path) -> None:
    files = {
        "agency.txt": (
            "agency_id,agency_name,agency_url,agency_timezone\n"
            "Tije,PT Transportasi Jakarta,https://transjakarta.co.id/,Asia/Jakarta\n"
        ),
        "routes.txt": (
            "route_id,agency_id,route_short_name,route_long_name,route_desc,route_type,route_color\n"
            "1,Tije,1,Blok M - Kota,BRT,3,D62126\n"
            "1A,Tije,1A,Pantai Maju - Balai Kota,Angkutan Umum Integrasi,3,D65E62\n"
            "1K,Tije,1K,Cibubur Junction - Blok M,Royaltrans,3,9C4782\n"
            "B11,Tije,B11,Bekasi Barat - Cawang,Transjabodetabek,3,FFFF6D\n"
            "JAK.10,Tije,JAK.10,Tanah Abang - Kota,Mikrotrans,3,00609C\n"
        ),
        "stops.txt": (
            "stop_id,stop_name,stop_lat,stop_lon\n"
            "H1,Blok M,-6.2444,106.7981\n"
            "H2,Tosari,-6.1972,106.8229\n"
            "H3,Bundaran HI,-6.1930,106.8230\n"
            "H4,Monas,-6.1753,106.8231\n"
            "HM1,Tanah Abang,-6.1852,106.8112\n"
            "HM2,Kota,-6.1372,106.8142\n"
        ),
        "calendar.txt": (
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
            "SH,1,1,1,1,1,1,1,20200101,20271231\n"
            "HK,1,1,1,1,1,0,0,20200101,20271231\n"
            "OLD,1,1,1,1,1,0,0,20200101,20251231\n"
        ),
        "calendar_dates.txt": (
            "service_id,date,exception_type\n"
            "SPEC,20261221,1\n"
        ),
        "shapes.txt": (
            "shape_id,shape_pt_sequence,shape_pt_lat,shape_pt_lon\n"
            # Outbound up Sudirman-Thamrin, U-turn just north of Monas, return leg past Bundaran HI
            "S_LOOP,1,-6.2444,106.7981\n"
            "S_LOOP,2,-6.1972,106.8229\n"
            "S_LOOP,3,-6.1930,106.8230\n"
            "S_LOOP,4,-6.1753,106.8231\n"
            "S_LOOP,5,-6.1700,106.8231\n"
            "S_LOOP,6,-6.1753,106.8235\n"
            "S_LOOP,7,-6.1930,106.8234\n"
            "S_LOOP,8,-6.1972,106.8233\n"
        ),
        "trips.txt": (
            "route_id,service_id,trip_id,trip_headsign,direction_id,shape_id\n"
            "1,SH,T_1,Monas,0,S_LOOP\n"
            "1A,HK,T_1A,Balai Kota,0,S_LOOP\n"
            "1K,SPEC,T_1K,Blok M,0,S_LOOP\n"
            "B11,OLD,T_B11_OLD,Cawang,0,S_LOOP\n"
            "JAK.10,SH,T_JAK10,Kota,0,\n"
        ),
        "stop_times.txt": (
            "trip_id,stop_sequence,stop_id,arrival_time,departure_time\n"
            # Deliberately tests U-turn loop: H2 & H3 appear on return leg close to outbound leg
            "T_1,1,H1,07:00:00,07:00:00\n"
            "T_1,2,H2,07:10:00,07:10:20\n"
            "T_1,3,H3,07:15:00,07:15:20\n"
            "T_1,4,H4,07:25:00,07:25:20\n"
            "T_1,5,H3,07:35:00,07:35:20\n"
            "T_1,6,H2,07:40:00,07:40:00\n"
            "T_1A,1,H1,07:05:00,07:05:00\n"
            "T_1A,2,H3,07:25:00,07:25:00\n"
            "T_1A,3,H4,07:35:00,07:35:00\n"
            "T_1K,1,H1,07:10:00,07:10:00\n"
            "T_1K,2,H4,07:40:00,07:40:00\n"
            "T_B11_OLD,1,H1,07:00:00,07:00:00\n"
            "T_B11_OLD,2,H4,07:30:00,07:30:00\n"
            "T_JAK10,1,HM1,07:00:00,07:00:00\n"
            "T_JAK10,2,HM2,07:30:00,07:30:00\n"
        ),
        "frequencies.txt": (
            "trip_id,start_time,end_time,headway_secs\n"
            "T_1,07:00:00,07:30:00,900\n"
            "T_1A,07:05:00,07:25:00,1200\n"
        ),
    }
    buf = io.BytesIO()
    with ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    path.write_bytes(buf.getvalue())


def test_transjakarta_route_desc_classification_and_operator_code(tmp_path: Path) -> None:
    gtfs_zip = tmp_path / "tj.zip"
    _build_tj_gtfs_zip(gtfs_zip)

    ds = read_gtfs(gtfs_zip, prefix="TJ:", tier="all", reference_date=date(2026, 12, 21))
    routes = {r["route_id"]: r for r in ds["routes"]}

    assert routes["TJ:1"]["mode_category"] == "brt"
    assert routes["TJ:1"]["traffic_weight"] == 0.4
    assert routes["TJ:1"]["operator_code"] == "TJ"

    assert routes["TJ:1A"]["mode_category"] == "mixed"
    assert routes["TJ:1A"]["traffic_weight"] == 0.8

    assert routes["TJ:1K"]["mode_category"] == "mixed"
    assert routes["TJ:1K"]["traffic_weight"] == 0.8

    assert routes["TJ:B11"]["mode_category"] == "mixed"
    assert routes["TJ:B11"]["traffic_weight"] == 0.8

    assert routes["TJ:JAK.10"]["mode_category"] == "mixed"
    assert routes["TJ:JAK.10"]["traffic_weight"] == 0.9

    # Expired calendar 'OLD' filtered out when reference_date=2026-12-21
    trip_ids = {t["trip_id"] for t in ds["trips"]}
    assert not any("T_B11_OLD" in tid for tid in trip_ids)
    # calendar_dates.txt 'SPEC' (2026-12-21 = Monday, bit 0) kept
    spec_trip = next(t for t in ds["trips"] if t["route_id"] == "TJ:1K")
    assert spec_trip["service_mask"] == 1
    # frequencies.txt expanded T_1 into 07:00, 07:15, 07:30
    t1_starts = sorted(t["start_sec"] for t in ds["trips"] if t["route_id"] == "TJ:1")
    assert t1_starts == [25200, 26100, 27000]


def test_gtfs_tiers_and_orphan_stop_pruning(tmp_path: Path) -> None:
    gtfs_zip = tmp_path / "tj.zip"
    _build_tj_gtfs_zip(gtfs_zip)

    brt = read_gtfs(gtfs_zip, prefix="TJ:", tier="brt", reference_date=date(2026, 12, 21))
    assert {r["route_id"] for r in brt["routes"]} == {"TJ:1"}
    assert "TJ:HM1" not in {s["stop_id"] for s in brt["stops"]}

    bus = read_gtfs(gtfs_zip, prefix="TJ:", tier="bus", reference_date=date(2026, 12, 21))
    assert {r["route_id"] for r in bus["routes"]} == {"TJ:1", "TJ:1A", "TJ:1K", "TJ:B11"}
    assert "TJ:HM1" not in {s["stop_id"] for s in bus["stops"]}
    assert "TJ:H1" in {s["stop_id"] for s in bus["stops"]}

    full = read_gtfs(gtfs_zip, prefix="TJ:", tier="all", reference_date=date(2026, 12, 21))
    assert "TJ:JAK.10" in {r["route_id"] for r in full["routes"]}
    assert "TJ:HM1" in {s["stop_id"] for s in full["stops"]}


def test_uturn_loop_projection_monotonic_and_non_negative_speed(tmp_path: Path) -> None:
    gtfs_zip = tmp_path / "tj_loop.zip"
    _build_tj_gtfs_zip(gtfs_zip)

    ds = read_gtfs(gtfs_zip, prefix="TJ:", tier="brt", reference_date=date(2026, 12, 21))
    pat = ds["patterns"][0]
    dists = [s["stop_dist_m"] for s in pat["stops"]]
    assert len(dists) == 6
    assert all(dists[i] <= dists[i + 1] for i in range(len(dists) - 1))

    # Direct DP check on a synthetic U-turn
    coords = [(106.82, -6.20), (106.82, -6.18), (106.8204, -6.18), (106.8204, -6.20)]
    cum = build_cumulative_distances(coords)
    res = locate_stops_along_pattern(
        coords,
        cum,
        [(106.8202, -6.195), (106.8202, -6.181), (106.8202, -6.195)],
    )
    assert res[0] <= res[1] <= res[2]
    assert res[2] > res[1]

    # Step loop trip through full duration without negative speed_mps
    idx = ScheduleIndex(ds)
    now = datetime(2026, 12, 21, 7, 30, 0, tzinfo=WIB)
    active = idx.due(now)
    assert active
    for t in active:
        for step in range(0, 60, 5):
            st = step_trip(t, now + timedelta(seconds=step), {})
            if st is not None:
                assert st.speed_mps >= 0.0


def test_multimodal_traffic_fusion_and_priority_lock(tmp_path: Path) -> None:
    gtfs_zip = tmp_path / "tj_corridor.zip"
    _build_tj_gtfs_zip(gtfs_zip)

    unified = build_unified_dataset(
        timetable_dirs=[Path("data/real/mrt-ns")],
        gtfs_zips=[gtfs_zip],
        corridors_preset="jabodetabek-30",
        gtfs_tier="bus",
    )
    assert any(r["route_id"] == "MRT:NS" for r in unified["routes"])
    assert any(r["route_id"] == "TJ:1" for r in unified["routes"])
    assert len(unified["corridors"]) == 30
    assert any(m["pattern_id"].startswith("TJ:") for m in unified["corridor_map"])

    now = datetime(2026, 12, 21, 7, 30, 0, tzinfo=WIB)
    store = MemoryStore()
    corridors = build_jabodetabek_30_corridors()
    poll_once(store, HistoricalMockProvider(), corridors, now)
    hist_traffic = store.traffic()

    # Run simulator index with historical peak slowdown first
    idx = ScheduleIndex(unified)
    active = idx.due(now)
    tj_trip = next(t for t in active if t.route_id == "TJ:1" and 600 <= t.progress_sec <= 1200)
    mrt_trip = next(t for t in active if t.route_id == "MRT:NS")

    tj_hist = step_trip(tj_trip, now + timedelta(seconds=5), hist_traffic)
    mrt_hist = step_trip(mrt_trip, now + timedelta(seconds=5), hist_traffic)
    assert tj_hist is not None and mrt_hist is not None
    assert tj_hist.source == "schedule_traffic_sim"
    assert tj_hist.confidence == pytest.approx(0.35)
    assert tj_hist.delay_sec > 0
    assert mrt_hist.source == "schedule_sim"
    assert mrt_hist.delay_sec == 0.0

    # With live TomTom-like corridor observation (has_live_traffic=True), confidence upgrades to 0.55
    live_traffic = {
        cid: {**entry, "has_live_traffic": True, "alpha": 1.6}
        for cid, entry in hist_traffic.items()
    }
    tj_live = step_trip(tj_trip, now + timedelta(seconds=10), live_traffic)
    mrt_live = step_trip(mrt_trip, now + timedelta(seconds=10), live_traffic)
    assert tj_live is not None and mrt_live is not None
    assert tj_live.source == "schedule_traffic_sim"
    assert tj_live.confidence == pytest.approx(0.55)
    assert mrt_live.source == "schedule_sim"
    assert mrt_live.delay_sec == 0.0

    # Verify Redis priority lock: crowd & live_gps > schedule_traffic_sim > schedule_sim
    assert (
        SOURCE_RANK["live_gps"]
        > SOURCE_RANK["crowd"]
        > SOURCE_RANK["schedule_traffic_sim"]
        > SOURCE_RANK["schedule_sim"]
    )
    crowd_state = VehicleState(
        vehicle_id=tj_live.vehicle_id,
        route_id=tj_live.route_id,
        pattern_id=tj_live.pattern_id,
        lat=tj_live.lat,
        lon=tj_live.lon,
        bearing=tj_live.bearing,
        speed_mps=tj_live.speed_mps,
        delay_sec=tj_live.delay_sec,
        source="crowd",
        confidence=0.85,
        grid=grid_key(tj_live.lon, tj_live.lat),
        updated_at=now + timedelta(seconds=12),
    )
    store.live_override_ids.add(crowd_state.vehicle_id)
    store.states[crowd_state.vehicle_id] = crowd_state
    assert flush_to_redis(store, [tj_live], store.live_override_ids) == 0
    assert store.states[crowd_state.vehicle_id].source == "crowd"
