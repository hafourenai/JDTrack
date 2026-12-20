import io
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from backend.geometry import haversine_m
from scripts.build_jabodetabek import build_jabodetabek_30_corridors, build_unified_dataset
from scripts.build_static_transit import read_gtfs, write_snapshots
from scripts.fetch_osm_rail import stitch_from_payload
from scripts.generate_mrt_timetable import generate_mrt_rows
from scripts.jabodetabek_catalog import KRL_BOGOR, MRT_NS, StationSpec, write_rail_outputs, write_timetable_csv
from scripts.parse_krl_schedule import convert_krl_trains, load_krl_source


def test_osm_track_stitching_shuffled_and_with_depot_branch() -> None:
    # 3 consecutive stations along a straight line, plus a fake depot spur branch
    stations = [
        StationSpec("S1", "Alpha", 106.8100, -6.4000),
        StationSpec("S2", "Beta", 106.8100, -6.3900),
        StationSpec("S3", "Gamma", 106.8100, -6.3800),
    ]
    # Nodes: main line 1..5, spur 3 -> 6 -> 7 (depot far east)
    payload = {
        "elements": [
            {"type": "node", "id": 1, "lon": 106.8100, "lat": -6.4000, "tags": {"railway": "station", "name": "Stasiun Alpha"}},
            {"type": "node", "id": 2, "lon": 106.8100, "lat": -6.3950},
            {"type": "node", "id": 3, "lon": 106.8100, "lat": -6.3900, "tags": {"railway": "station", "name": "Beta"}},
            # Tiny 4 m gap between node 3 and node 30 (tests gap-bridging tolerance)
            {"type": "node", "id": 30, "lon": 106.81003, "lat": -6.3900},
            {"type": "node", "id": 4, "lon": 106.8100, "lat": -6.3850},
            {"type": "node", "id": 5, "lon": 106.8100, "lat": -6.3800, "tags": {"railway": "station", "name": "Gamma"}},
            # Depot branch nodes
            {"type": "node", "id": 6, "lon": 106.8200, "lat": -6.3900},
            {"type": "node", "id": 7, "lon": 106.8300, "lat": -6.3900},
            # Ways intentionally shuffled & reversed, plus depot spur
            {"type": "way", "id": 103, "nodes": [5, 4, 30], "tags": {"railway": "rail"}},
            {"type": "way", "id": 102, "nodes": [3, 6, 7], "tags": {"railway": "rail"}},
            {"type": "way", "id": 101, "nodes": [1, 2, 3], "tags": {"railway": "rail"}},
        ]
    }

    res = stitch_from_payload(payload, stations, allowed_railway=["rail"], tolerance_m=12.0)
    assert res.station_sources == ["osm", "osm", "osm"]
    # Must NOT visit depot nodes (lon >= 106.82)
    assert all(lon < 106.811 for lon, _ in res.coords)
    assert res.coords[0] == pytest.approx((106.8100, -6.4000))
    assert res.coords[-1] == pytest.approx((106.8100, -6.3800))
    assert 2100 < res.length_m < 2350


def test_generate_mrt_timetable_headways_and_monotonic() -> None:
    rows = generate_mrt_rows()
    assert len(rows) > 0

    # Group by train_number
    by_train: dict[str, list[dict]] = {}
    for r in rows:
        by_train.setdefault(r["train_number"], []).append(r)

    # Every train hits all 13 stations with car_count=6 and non-decreasing times
    for tno, trows in by_train.items():
        assert len(trows) == len(MRT_NS.stations)
        assert all(int(x["car_count"]) == 6 for x in trows)
        prev = -1
        for x in trows:
            h1, m1, s1 = map(int, x["arrival_hhmmss"].split(":"))
            h2, m2, s2 = map(int, x["departure_hhmmss"].split(":"))
            arr = h1 * 3600 + m1 * 60 + s1
            dep = h2 * 3600 + m2 * 60 + s2
            assert arr >= prev
            assert dep >= arr
            prev = dep

    # Check weekday peak (07:00-09:00 -> 5 min headway) vs off-peak (10:00-11:00 -> 10 min)
    wk_dir0_starts = sorted(
        int(trows[0]["departure_hhmmss"].split(":")[0]) * 3600
        + int(trows[0]["departure_hhmmss"].split(":")[1]) * 60
        for trows in by_train.values()
        if trows[0]["service_mask"] == 31 and trows[0]["direction_id"] == 0
    )
    peak_diffs = {
        b - a
        for a, b in zip(wk_dir0_starts, wk_dir0_starts[1:])
        if 7 * 3600 <= a < 9 * 3600 and 7 * 3600 <= b <= 9 * 3600
    }
    offpeak_diffs = {
        b - a
        for a, b in zip(wk_dir0_starts, wk_dir0_starts[1:])
        if 10 * 3600 <= a < 12 * 3600 and 10 * 3600 <= b <= 12 * 3600
    }
    assert peak_diffs == {300}
    assert offpeak_diffs == {600}


def test_parse_krl_schedule_aliases_rollover_and_validation() -> None:
    trains = load_krl_source(Path("data/templates/krl_bogor_sample.json"))
    rows = convert_krl_trains(trains)

    ka1192 = [r for r in rows if r["train_number"] == "1192"]
    assert ka1192[0]["stop_id"] == "DP"
    assert ka1192[0]["arrival_hhmmss"] == "07:00:00"
    assert ka1192[1]["stop_id"] == "DPB"
    assert ka1192[1]["arrival_hhmmss"] == "07:03:00"
    assert ka1192[1]["departure_hhmmss"] == "07:03:30"
    # Manggarai gets 60s dwell
    mri = next(r for r in ka1192 if r["stop_id"] == "MRI")
    assert mri["arrival_hhmmss"] == "07:30:00"
    assert mri["departure_hhmmss"] == "07:31:00"
    assert ka1192[-1]["stop_id"] == "JAKK"

    # KA 1507 crosses midnight: 23:57 -> 00:15 becomes 24:15:00
    ka1507 = [r for r in rows if r["train_number"] == "1507"]
    dpb_night = next(r for r in ka1507 if r["stop_id"] == "DPB")
    assert dpb_night["arrival_hhmmss"] == "24:15:00"
    assert ka1507[-1]["arrival_hhmmss"] == "24:42:00"

    # Backward clock must raise ValueError
    with pytest.raises(ValueError, match="Non-monotonic"):
        convert_krl_trains(
            [
                {
                    "train_number": "9999",
                    "origin": "DP",
                    "destination": "JAKK",
                    "stops": [
                        {"station_name": "DP", "time_wib": "08:10"},
                        {"station_name": "DPB", "time_wib": "08:05"},
                    ],
                }
            ]
        )


def _make_memory_gtfs_zip(path: Path) -> None:
    files = {
        "routes.txt": (
            "route_id,agency_id,route_short_name,route_long_name,route_type,route_color\n"
            "TJ1,TJ,1,Blok M - Kota,3,0EA5E9\n"
            "JAK10,TJ,JAK10,Tanah Abang - Kota Mikrotrans,3,EC4899\n"
        ),
        "stops.txt": (
            "stop_id,stop_name,stop_lat,stop_lon\n"
            "S1,Blok M,-6.2444,106.7981\n"
            "S2,Bundaran HI,-6.1930,106.8230\n"
            "S3,Kota,-6.1372,106.8142\n"
        ),
        # No calendar.txt — only calendar_dates.txt (2026-12-21=Mon, 2026-12-22=Tue, 2026-12-23=Wed)
        "calendar_dates.txt": (
            "service_id,date,exception_type\n"
            "SVC_WK,20261221,1\n"
            "SVC_WK,20261222,1\n"
            "SVC_WK,20261223,2\n"
        ),
        "trips.txt": (
            "route_id,service_id,trip_id,direction_id,trip_headsign\n"
            "TJ1,SVC_WK,T_BRT,0,Kota\n"
            "JAK10,SVC_WK,T_MIKRO,0,Kota\n"
        ),
        "stop_times.txt": (
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
            "T_BRT,06:00:00,06:00:00,S1,1\n"
            "T_BRT,06:20:00,06:20:20,S2,2\n"
            "T_BRT,06:40:00,06:40:00,S3,3\n"
            "T_MIKRO,07:00:00,07:00:00,S1,1\n"
            "T_MIKRO,07:30:00,07:30:00,S3,2\n"
        ),
        "frequencies.txt": (
            "trip_id,start_time,end_time,headway_secs\n"
            "T_BRT,06:00:00,07:00:00,1800\n"
        ),
    }
    buf = io.BytesIO()
    with ZipFile(buf, "w") as z:
        for name, content in files.items():
            z.writestr(name, content)
    path.write_bytes(buf.getvalue())


def test_gtfs_frequencies_calendar_dates_and_mode_classification(tmp_path: Path) -> None:
    gtfs_zip = tmp_path / "tj_sample.zip"
    _make_memory_gtfs_zip(gtfs_zip)

    data = read_gtfs(gtfs_zip, prefix="TJ:")
    routes_by_id = {r["route_id"]: r for r in data["routes"]}
    assert routes_by_id["TJ:TJ1"]["mode_category"] == "brt"
    assert routes_by_id["TJ:TJ1"]["traffic_weight"] == 0.4
    assert routes_by_id["TJ:JAK10"]["mode_category"] == "mixed"
    assert routes_by_id["TJ:JAK10"]["traffic_weight"] == 0.9

    # T_BRT expanded via frequencies.txt into 06:00, 06:30, 07:00 (3 trips) + 1 T_MIKRO trip
    brt_trips = sorted(
        (t for t in data["trips"] if t["route_id"] == "TJ:TJ1"),
        key=lambda t: t["start_sec"],
    )
    assert [t["trip_id"] for t in brt_trips] == [
        "TJ:T_BRT@21600",
        "TJ:T_BRT@23400",
        "TJ:T_BRT@25200",
    ]
    assert [t["start_sec"] for t in brt_trips] == [21600, 23400, 25200]
    # Monday (bit 0 = 1) + Tuesday (bit 1 = 2) -> mask 3 (Wednesday removed via exception_type=2)
    assert brt_trips[0]["service_mask"] == 3


def test_unified_multi_operator_builder_and_30_corridors(tmp_path: Path) -> None:
    mrt_dir = tmp_path / "mrt-ns"
    krl_dir = tmp_path / "krl-bogor"
    write_rail_outputs(
        MRT_NS,
        [(s.lon, s.lat) for s in MRT_NS.stations],
        [(s, s.lon, s.lat) for s in MRT_NS.stations],
        mrt_dir,
    )
    write_timetable_csv(generate_mrt_rows()[:26], mrt_dir / "timetable.csv")

    write_rail_outputs(
        KRL_BOGOR,
        [(s.lon, s.lat) for s in KRL_BOGOR.stations],
        [(s, s.lon, s.lat) for s in KRL_BOGOR.stations],
        krl_dir,
    )
    krl_rows = convert_krl_trains(load_krl_source(Path("data/templates/krl_bogor_sample.json")))
    write_timetable_csv(krl_rows, krl_dir / "timetable.csv")

    gtfs_zip = tmp_path / "tj.zip"
    _make_memory_gtfs_zip(gtfs_zip)

    corridors = build_jabodetabek_30_corridors()
    assert len(corridors) == 30
    assert all(len(c["typical_speed_mps"]) == 24 for c in corridors)

    unified = build_unified_dataset(
        timetable_dirs=[mrt_dir, krl_dir],
        gtfs_zips=[gtfs_zip],
        corridors_preset="jabodetabek-30",
    )
    route_ids = {r["route_id"] for r in unified["routes"]}
    assert {"MRT:NS", "KRL:BOGOR", "TJ:TJ1", "TJ:JAK10"}.issubset(route_ids)
    assert len(unified["corridors"]) == 30
    assert len(unified["corridor_map"]) > 0

    snap_dir = tmp_path / "static_out"
    ver = write_snapshots(unified, snap_dir)
    manifest = json.loads((snap_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == ver
    for fname in manifest["files"].values():
        assert (snap_dir / fname).is_file()
        assert (snap_dir / (fname + ".gz")).is_file()
