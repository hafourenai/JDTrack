import pytest
from scripts.tj_motion import anchors, add_motion


def test_relative_overnight():
    p = {"route_id": "TJ:1", "pattern_id": "TJ:static:a",
         "stops": [{"stop_id": "TJ:a", "stop_dist_m": 0}, {"stop_id": "TJ:b", "stop_dist_m": 600}]}
    rows = [dict(stop_sequence=i, stop_id=k, arrival_time=t, departure_time=t)
            for i, (k, t) in enumerate([("a", "23:59:00"), ("b", "24:01:00")])]
    assert anchors(p, rows[::-1]) == [[0, 0], [120, 120]]
    assert len(add_motion({"patterns": [p, dict(p, pattern_id="TJ:static:b")]}, {"a": rows})) == 2
    assert "tj_offsets" not in p
    for invalid in [[], rows[:1], rows[::-1][:1]]:
        with pytest.raises(ValueError):
            anchors(p, invalid)
    for length in [0, 2401]:
        p["stops"][1]["stop_dist_m"] = length
        with pytest.raises(ValueError):
            anchors(p, rows)
    rows[1]["arrival_time"] = "00:01:00"
    with pytest.raises(ValueError, match="clock order"):
        anchors(p, rows)
