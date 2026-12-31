import json

from scripts.capture_krl_har import collect


def entry(status=200, stamp="2026-12-31T02:00:00Z", host="www.kci.id", extra=None):
    row = {
        "train_id": "123", "ka_name": "COMMUTER LINE BOGOR",
        "route_name": "A-B", "dest": "B", "time_est": "08:00:00",
        "color": "#123456", "dest_time": "08:10:00", "session": "private-value",
    }
    row.update(extra or {})
    return {
        "startedDateTime": stamp,
        "request": {"url": f"https://{host}/api/krl/schedules?stationid=A&timefrom=00:00&timeto=23:59",
                    "method": "GET", "headers": [{"name": "Cookie", "value": "private-cookie"}]},
        "response": {"status": status, "content": {"text": json.dumps({"status": 200, "data": [row]})}},
    }


def har(*entries):
    return {"log": {"entries": list(entries)}}


def test_import_is_offline_allowlisted_and_does_not_preserve_session():
    valid = entry()
    snapshot = collect([har(valid, entry(429), entry(host="example.com")), har(valid)])
    day = snapshot["records_by_capture_date"]["2026-12-31"]
    assert len(day["boards"]) == 1
    assert day["coverage"]["status"] == "unverified"
    assert day["coverage"]["missing_train_itineraries"] == ["123"]
    assert snapshot["import_stats"] == {"ignored": 1, "rejected": 1, "duplicates": 1, "conflicts": 0}
    assert "private-value" not in json.dumps(snapshot)
    assert "private-cookie" not in json.dumps(snapshot)


def test_capture_days_are_not_merged_as_one_service_day():
    snapshot = collect([har(entry(), entry(stamp="2026-12-31T19:00:00Z"))])
    assert set(snapshot["records_by_capture_date"]) == {"2026-12-31", "2027-01-01"}


def test_conflicting_data_keeps_first_capture_and_reports_conflict():
    snapshot = collect([har(entry(), entry(stamp="2026-12-31T03:00:00Z", extra={"time_est": "08:02:00"}))])
    day = snapshot["records_by_capture_date"]["2026-12-31"]
    assert day["boards"][0]["rows"][0]["time_est"] == "08:00:00"
    assert snapshot["import_stats"]["conflicts"] == 1

def train_entry(train_id, stamp="2026-12-31T02:00:00Z", time="08:00:00"):
    rows = [
        dict(train_id=train_id, ka_name="COMMUTER LINE BOGOR", station_id="A",
             station_name="A", time_est=time, transit_station=False, color="#123456", transit=[]),
        dict(train_id=train_id, ka_name="COMMUTER LINE BOGOR", station_id="B",
             station_name="B", time_est="08:10:00", transit_station=False, color="#123456", transit=[]),
    ]
    return {"startedDateTime": stamp,
            "request": {"url": f"https://www.kci.id/api/krl/train-schedule?trainid={train_id}", "method": "GET"},
            "response": {"status": 200, "content": {"text": json.dumps({"status": 200, "data": rows})}}}


def test_base_merge_keeps_existing_train_adds_new_train_and_reports_conflict():
    base = collect([har(train_entry("101"))])
    new = collect([har(train_entry("101"), train_entry("101", time="08:05:00"), train_entry("102"),
                       train_entry("101", stamp="2026-12-31T19:00:00Z"))], [base])
    days = new["records_by_capture_date"]
    assert set(days["2026-12-31"]["itineraries"]) == {"101", "102"}
    assert days["2026-12-31"]["itineraries"]["101"] == base["records_by_capture_date"]["2026-12-31"]["itineraries"]["101"]
    assert days["2026-12-31"]["coverage"]["itineraries_captured"] == 2
    assert days["2026-12-31"]["coverage"]["itineraries_by_line"] == {"COMMUTER LINE BOGOR": 2}
    assert set(days["2027-01-01"]["itineraries"]) == {"101"}
    assert new["import_stats"]["duplicates"] == new["import_stats"]["conflicts"] == 1
    assert new["conflict_keys"] == [["2026-12-31", "train-schedule", "101"]]
