from pathlib import Path
import json

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.api.openkrl import load_kci_snapshot_board
from backend.cctv_registry import CctvRegistry
from backend.config import Settings
from backend.store import MemoryStore
from backend.workers.transit_simulator import load_snapshots
from scripts.build_tj_static import DAYS, intervals, point, read_feed

ROOT = Path(".tmp/tj-20270102/review-dp")
BASE = Path(".tmp/official_kci_gx0_brhr/review-skb")


def test_intervals_and_guards(tmp_path):
    calendar = {k:"1" if i < 5 else "0" for i,k in enumerate(DAYS)}
    calendar.update(start_date="20040115",end_date="20281231")
    row = dict(start_time="05:00:00",end_time="22:00:00",headway_secs="360",exact_times="0")
    assert intervals([row],calendar)[0] == dict(start="05:00:00",end="22:00:00",days=31,
        seconds=360,exact=False,since="20040115",until="20281231")
    assert intervals([{**row,"exact_times":"1"}],calendar)[0]["exact"]
    with pytest.raises(ValueError):
        intervals([row,row],calendar)
    with pytest.raises(ValueError):
        point(0,0)
    source = tmp_path/"other.zip"
    source.write_bytes(b"unreviewed")
    with pytest.raises(ValueError):
        read_feed(source)


@pytest.mark.skipif(not ROOT.exists() or not BASE.exists(), reason="Local review bundles required")
def test_review_api():
    app = create_app(MemoryStore(), Settings(static_dir=ROOT.resolve(),cctv_mock_mode=True,
        require_trusted_schedules=True), cctv_registry=CctvRegistry(providers={},cameras={}))
    client = TestClient(app)
    manifest = json.loads((ROOT/"manifest.json").read_text())
    def get(key):
        response = client.get("/api/static/"+manifest["files"][key])
        assert response.status_code == 200
        return response.json()
    core = get("core")
    routes = [r for r in core["routes"] if r.get("tj")]
    assert len(routes) == 242
    assert sum(r["tj"]["catalogued"] for r in routes) == 236
    windows = [w for r in routes for v in r["tj"]["variants"] for w in v["windows"]]
    assert len(windows) == 749 and sum(w["exact"] for w in windows) == 1
    assert all(w["until"]=="20281231" for w in windows)
    patterns = [p for p in get("patterns")["patterns"] if p["route_id"].startswith("TJ:")]
    assert len(patterns) == 696
    assert {p["pattern_id"] for p in patterns} == {v["pattern"] for r in routes for v in r["tj"]["variants"]}
    assert all(p["pattern_id"] != "TJ:static:JAK.30-R01" for p in patterns)
    assert len({s["stop_id"] for p in patterns for s in p["stops"]}) == 7861
    base = load_snapshots(str(BASE))
    rest = get("rest")
    for key in ("trips","stop_times","corridors"):
        assert base[key] == rest[key]
    assert load_kci_snapshot_board(BASE) == load_kci_snapshot_board(ROOT)
    assert not any(t["route_id"].startswith("TJ:") for t in rest["trips"])
    resp = client.get("/api/openkrl/bogor/DP?service_date=2027-01-05")
    assert resp.json()["metadata"]["source_label"] == "Jadwal resmi KCI"
