from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from backend.workers.transit_simulator import SimClock
from scripts.generate_krl_timetable import KRL_PRESETS, generate_krl_rows

WIB = ZoneInfo("Asia/Jakarta")


def test_sim_clock_default_uses_real_wib_time() -> None:
    clock = SimClock("", 1.0)
    assert clock.is_overridden is False
    before = datetime.now(WIB)
    actual = clock.now()
    after = datetime.now(WIB)
    assert before <= actual <= after


def test_sim_clock_override_and_scale() -> None:
    clock = SimClock("07:30", 2.0)
    assert clock.is_overridden is True
    now = clock.now()
    assert now.tzinfo == WIB
    assert now.hour == 7 and now.minute == 30


@pytest.mark.parametrize("preset_name", sorted(KRL_PRESETS))
def test_generate_krl_timetable_all_4_lines(preset_name: str) -> None:
    rows = generate_krl_rows(preset_name, data_dir=Path("data/real"))
    assert len(rows) > 0

    grouped: dict[tuple[str, int], list[dict]] = {}
    for r in rows:
        grouped.setdefault((r["train_number"], int(r["service_mask"])), []).append(r)

    # No duplicate KA numbers within a service_mask, all monotonic, car_count=8
    for (tno, mask), trows in grouped.items():
        assert len(trows) >= 2
        assert all(int(x["car_count"]) == 8 for x in trows)
        prev = -1
        for x in trows:
            h1, m1, s1 = map(int, x["arrival_hhmmss"].split(":"))
            h2, m2, s2 = map(int, x["departure_hhmmss"].split(":"))
            arr = h1 * 3600 + m1 * 60 + s1
            dep = h2 * 3600 + m2 * 60 + s2
            assert arr >= prev
            assert dep >= arr
            prev = dep

    if preset_name == "krl-bogor":
        # Check Depok -> Depok Baru travel duration is realistic (~2-3.5 min)
        sample_trip = next(
            trows for (_, mask), trows in grouped.items()
            if mask == 31 and trows[0]["stop_id"] == "DP" and trows[0]["direction_id"] == 0
        )
        dp_dep = sample_trip[0]["departure_hhmmss"]
        dpb_arr = sample_trip[1]["arrival_hhmmss"]
        h1, m1, s1 = map(int, dp_dep.split(":"))
        h2, m2, s2 = map(int, dpb_arr.split(":"))
        dur = (h2 * 3600 + m2 * 60 + s2) - (h1 * 3600 + m1 * 60 + s1)
        assert 120 <= dur <= 240
