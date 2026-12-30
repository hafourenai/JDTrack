import csv
import json
from pathlib import Path

import pytest

from scripts.generate_lrt_timetable import LRT_PRESETS, generate_lrt_rows
from scripts.jabodetabek_catalog import PRESETS, write_rail_outputs
from scripts.parse_krl_schedule import convert_krl_trains, load_krl_source
from scripts.validate_rail_tracks import validate_rail_dir


def test_all_8_rail_presets_present_and_valid() -> None:
    expected = {
        "mrt-ns",
        "krl-bogor",
        "lrt-jabodebek-cb",
        "lrt-jabodebek-bk",
        "lrt-jakarta",
        "krl-cikarang",
        "krl-rangkasbitung",
        "krl-tangerang",
    }
    assert expected.issubset(PRESETS.keys())
    assert len(PRESETS["lrt-jabodebek-cb"].stations) == 12
    assert PRESETS["lrt-jabodebek-cb"].car_count == 6
    assert len(PRESETS["lrt-jabodebek-bk"].stations) == 14
    assert PRESETS["lrt-jabodebek-bk"].car_count == 6
    assert len(PRESETS["lrt-jakarta"].stations) == 6
    assert PRESETS["lrt-jakarta"].car_count == 2


@pytest.mark.parametrize("preset_name,expected_cars,expected_stations", [
    ("lrt-jabodebek-cb", 6, 12),
    ("lrt-jabodebek-bk", 6, 14),
    ("lrt-jakarta", 2, 6),
])
def test_generate_lrt_timetable_operational(preset_name: str, expected_cars: int, expected_stations: int) -> None:
    rows = generate_lrt_rows(preset_name)
    assert len(rows) > 0

    by_train: dict[str, list[dict]] = {}
    for r in rows:
        by_train.setdefault(r["train_number"], []).append(r)

    for tno, trows in by_train.items():
        assert len(trows) == expected_stations
        assert all(int(x["car_count"]) == expected_cars for x in trows)
        prev = -1
        for x in trows:
            h1, m1, s1 = map(int, x["arrival_hhmmss"].split(":"))
            h2, m2, s2 = map(int, x["departure_hhmmss"].split(":"))
            arr = h1 * 3600 + m1 * 60 + s1
            dep = h2 * 3600 + m2 * 60 + s2
            assert arr >= prev
            assert dep >= arr
            prev = dep

    # First train starts at 05:30 WIB (19800s)
    dir0_wk = [
        trows[0]["departure_hhmmss"]
        for trows in by_train.values()
        if trows[0]["service_mask"] == 31 and trows[0]["direction_id"] == 0
    ]
    assert min(dir0_wk) == "05:30:00"
    assert max(dir0_wk) <= "22:30:00"


def test_validate_rail_tracks_detects_jumps_snaps_and_non_monotonic(tmp_path: Path) -> None:
    # 1. Clean 2-vertex track with 3 stations along it -> ok=True
    clean_dir = tmp_path / "clean"
    clean_dir.mkdir()
    (clean_dir / "track_dir0.geojson").write_text(
        json.dumps(
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[106.8000, -6.2000], [106.8020, -6.2000], [106.8040, -6.2000]],
                },
            }
        ),
        encoding="utf-8",
    )
    with (clean_dir / "stops.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["stop_id", "name", "lat", "lon", "default_dwell_s"])
        w.writerow(["A", "Alpha", "-6.2000", "106.8000", "30"])
        w.writerow(["B", "Beta", "-6.2000", "106.8020", "30"])
        w.writerow(["C", "Gamma", "-6.2000", "106.8040", "30"])

    rep_ok = validate_rail_dir(clean_dir)
    assert rep_ok.ok is True
    assert not rep_ok.jumps and not rep_ok.bad_snaps and not rep_ok.non_monotonic

    # 2. Inject >500m jump + >100m snap + reversed station order -> ok=False
    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    (bad_dir / "track_dir0.geojson").write_text(
        json.dumps(
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[106.8000, -6.2000], [106.8100, -6.2000]],  # ~1.1 km jump
                },
            }
        ),
        encoding="utf-8",
    )
    with (bad_dir / "stops.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["stop_id", "name", "lat", "lon", "default_dwell_s"])
        w.writerow(["B", "Beta", "-6.2000", "106.8100", "30"])
        w.writerow(["A", "Alpha", "-6.2050", "106.8000", "30"])  # >500 m off track & backwards!

    rep_bad = validate_rail_dir(bad_dir, max_jump_m=500.0, max_snap_m=100.0)
    assert rep_bad.ok is False
    assert len(rep_bad.jumps) == 1
    assert len(rep_bad.bad_snaps) == 1
    assert len(rep_bad.non_monotonic) == 1


def test_parse_krl_station_matrix_nambo_and_deduplication(tmp_path: Path) -> None:
    matrix_csv = tmp_path / "krl_matrix.csv"
    matrix_csv.write_text(
        "station_name,KA 1192,KA 1550,KA 1192\n"
        "Nambo,-,06:10,-\n"
        "Depok,07:00,06:35,07:00\n"
        "Depok Baru,07:03,-,07:03\n"
        "Manggarai,07:30,07:05,07:30\n"
        "Jakarta Kota,07:47,07:22,07:47\n",
        encoding="utf-8",
    )
    trains = load_krl_source(matrix_csv)
    rows = convert_krl_trains(trains)

    ka_numbers = [r["train_number"] for r in rows]
    # KA 1192 appears only once (4 stops) and KA 1550 (Nambo -> Jakarta Kota) has direction_id=0
    assert ka_numbers.count("1192") == 4
    assert ka_numbers.count("1550") == 4
    ka1550 = [r for r in rows if r["train_number"] == "1550"]
    assert ka1550[0]["stop_id"] == "NMO"
    assert ka1550[0]["direction_id"] == 0
    assert ka1550[-1]["stop_id"] == "JAKK"


def test_nambo_geometry_and_shared_trunk() -> None:
    from backend.geometry import build_cumulative_distances, haversine_m
    from scripts.jabodetabek_catalog import EXTRA_STATION_ALIASES

    root = Path("data/real/krl-bogor")
    with (root / "stops.csv").open() as f:
        stops = list(csv.DictReader(f))
    assert len(stops) == 27
    assert [s["stop_id"] for s in stops[-3:]] == ["PDRG", "CBN", "NMO"]
    for direction in (0, 1):
        main = json.loads((root / f"track_dir{direction}.geojson").read_bytes())["geometry"]["coordinates"]
        branch = json.loads((root / f"track_nambo_dir{direction}.geojson").read_bytes())["geometry"]["coordinates"]
        assert len(main) == 786
        if direction:
            main.reverse()
            branch.reverse()
        fork = branch.index(main[252])
        assert branch[fork:] == main[252:]
        assert 13000 < build_cumulative_distances(branch[:fork+1])[-1] < 14000
        assert max(haversine_m(a,b) for a,b in zip(branch, branch[1:fork+1])) < 500
        for code in ("PDRG", "CBN", "NMO"):
            station = EXTRA_STATION_ALIASES[code]
            assert min(haversine_m((station.lon, station.lat), c) for c in branch) < 30
