from datetime import date, datetime
import json
from shutil import copyfile
from zoneinfo import ZoneInfo
from pathlib import Path
import re
from typing import get_args
from zipfile import ZipFile

import pytest

from backend.schedule import (SOURCE_FIELDS, PersistedScheduleProvenance, ScheduleProvenance, is_schedule_currently_effective,
                              route_metadata, vehicle_schedule)
from scripts.fetch_transjakarta_gtfs import inspect_gtfs_zip

OFFICIAL = dict(schedule_provenance="verified_official", source_label="Fixture operator",
                source_url="https://example.org/timetable", source_retrieved_at="2026-12-30",
                source_sha256="a" * 64, source_effective_from="2025-12-13")


@pytest.mark.parametrize("field", ["source_label", "source_url", "source_retrieved_at", "source_sha256"])
def test_promotion_requires_evidence(field):
    with pytest.raises(ValueError):
        route_metadata({k: v for k, v in OFFICIAL.items() if k != field})


@pytest.mark.parametrize(("field", "value"), [("source_url", "operator.pdf"), ("source_sha256", "A" * 64),
                         ("source_effective_from", "2025-02-30"), ("source_retrieved_at", "20260101")])
def test_reject_malformed_evidence(field, value):
    with pytest.raises(ValueError):
        route_metadata({**OFFICIAL, field: value})


def test_legacy_route_and_date_boundaries():
    assert vehicle_schedule({})["schedule_provenance"] == "synthetic_estimate"
    assert vehicle_schedule({"route_id": "TJ:1"})["schedule_provenance"] == "gtfs_unverified"
    assert vehicle_schedule({"schedule_provenance": "other"})["schedule_provenance"] == "synthetic_estimate"
    assert vehicle_schedule({"schedule_provenance": "verified_official"})["schedule_provenance"] == "synthetic_estimate"
    active = route_metadata(OFFICIAL)
    assert not is_schedule_currently_effective(active, date(2025, 12, 12))
    assert is_schedule_currently_effective(active, date(2028, 1, 1))
    active["source_effective_until"] = "2026-01-01"
    for day in (date(2025, 12, 13), date(2025, 12, 26), date(2026, 1, 1)):
        assert is_schedule_currently_effective(active, day)
    assert not is_schedule_currently_effective(active, date(2026, 1, 2))


def test_inspect_local_zip(tmp_path):
    path = tmp_path / "gtfs.zip"
    calendar = ("service_id,start_date,end_date,monday,tuesday,wednesday,thursday,friday,saturday,sunday\n"
                "DAILY,20250101,20271231,1,1,1,1,1,1,1\n")
    tables = {"routes.txt": "route_id,route_short_name,route_type\nR,R,3\n",
              "agency.txt": "agency_name,agency_timezone,agency_url\nTest,Asia/Jakarta,https://example.org\n",
              "trips.txt": "route_id,service_id,trip_id\nR,DAILY,T\n",
              "stops.txt": "stop_id,stop_name,stop_lat,stop_lon\nA,A,-6,106\nB,B,-6,107\n",
              "stop_times.txt": "trip_id,stop_id,stop_sequence,arrival_time,departure_time\n"
                                "T,A,1,06:00:00,06:00:00\nT,B,2,07:00:00,07:00:00\n",
              "feed_info.txt": "feed_publisher_name,feed_publisher_url,feed_lang\nTest,https://example.org,id\n",
              "calendar_dates.txt": "service_id,date,exception_type\n"}
    for complete in (True, False):
        with ZipFile(path, "w") as z:
            for name, content in tables.items():
                if complete or name not in ("feed_info.txt", "calendar_dates.txt"):
                    z.writestr(name, content)
            if not complete:
                calendar += "HJ,20250101,20251231,1,1,1,1,1,1,1\nX,20050101,20050102,1,1,1,1,1,1,1\n"
                z.writestr("frequencies.txt", "trip_id,start_time,end_time,headway_secs\nT,06:00:00,08:00:00,300\n")
            z.writestr("calendar.txt", calendar)
        report = inspect_gtfs_zip(path, date(2026, 12, 30))
        assert report["requires_review"] != complete
        assert report["present"]["feed_info.txt"] == complete
        assert report["services"]["active"] == ["DAILY"]
        assert report["services"]["expired"] == ([] if complete else ["HJ", "X"])
        assert report["frequency_rows"] == int(not complete)
        metadata = {**OFFICIAL, "source_sha256": report["source_sha256"]}
        classified = inspect_gtfs_zip(path, date(2026, 12, 30), metadata)
        assert classified["schedule_provenance"] == ("verified_official" if complete else "gtfs_unverified")


def test_official_metadata_flows_from_import_to_simulated_vehicle(tmp_path):
    from backend.workers.transit_simulator import ScheduleIndex, step_trip
    from scripts.import_timetable import build_timetable_dataset

    templates = Path("data/templates")
    timetable = tmp_path / "timetable.csv"
    copyfile(templates / "timetable.csv", timetable)
    (tmp_path / "route.json").write_text(json.dumps(OFFICIAL))
    data = build_timetable_dataset(templates / "track.geojson", templates / "stops.csv", timetable)
    index = ScheduleIndex(data)
    now = datetime(2026, 12, 30, 7, 1, tzinfo=ZoneInfo("Asia/Jakarta"))
    trip = index.due(now)[0]
    state = step_trip(trip, now, {}).model_dump(mode="json")
    assert state["is_estimated"] and state["telemetry_status"] == "schedule_estimated"
    assert state["schedule_provenance"] == "verified_official"
    assert state["schedule_source_label"] == OFFICIAL["source_label"]
    assert state["schedule_effective_from"] == OFFICIAL["source_effective_from"]


def test_migration_contract():
    sql = Path("db/migrations/005_schedule_provenance.sql").read_text()
    assert re.findall(r"ADD COLUMN IF NOT EXISTS (\w+)", sql) == ["schedule_provenance", *SOURCE_FIELDS]
    assert "DEFAULT 'synthetic_estimate'" in sql
    sql_enum = sql.split("CHECK (schedule_provenance IN (")[1].split("))")[0]
    ts = Path("frontend/src/types/transit.ts").read_text(encoding="utf-8")
    ts_enum = ts.split("export type ScheduleProvenance = ")[1].split(";")[0]
    assert set(re.findall("'([a-z_]+)'", sql_enum)) == set(get_args(PersistedScheduleProvenance))
    assert set(re.findall("'([a-z_]+)'", ts_enum)) == set(get_args(ScheduleProvenance))
    assert set(get_args(ScheduleProvenance)) - set(get_args(PersistedScheduleProvenance)) == {"kci_snapshot_unverified", "lrtj_snapshot_unverified", "gapeka_planned"}
    assert "transit_stop" not in sql and "transit_trip" not in sql


def test_archived_gtfs_evidence():
    report = inspect_gtfs_zip(Path("data/real/transjakarta/gtfs.zip"), date(2026, 12, 30))
    assert report["frequency_rows"] == 747 and report["file_count"] == 13
    assert report["frequency_trip_count"] == 694 and len(report["frequency_routes"]) == 241
    assert report["services"]["expired"] == ["HJ", "X"]
    assert report["requires_review"] and report["schedule_provenance"] == "gtfs_unverified"
