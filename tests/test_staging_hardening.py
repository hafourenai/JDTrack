import json

from fastapi.testclient import TestClient

from backend.api.crowd import _load_crowd_index
from backend.api.main import create_app
from backend.config import Settings
from backend.cctv_registry import CctvRegistry
from backend.store import MemoryStore


def test_health_and_vercel_regex_cors(tmp_path):
    app = create_app(
        MemoryStore(),
        Settings(
            cctv_mock_mode=True,
            cors_origins="",
            cors_origin_regex=r"^https://.*\.vercel\.app$",
            static_dir=tmp_path,
        ),
        cctv_registry=CctvRegistry(providers={}, cameras={}),
    )
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}
        response = client.get("/api/cctv/cameras", headers={"Origin": "https://jdtrack-preview.vercel.app"})
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == "https://jdtrack-preview.vercel.app"
        assert "etag" in response.headers["access-control-expose-headers"].lower()


def test_crowd_index_loads_without_rest_snapshot(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"version": "v", "files": {
        "core": "core-a.json", "patterns": "patterns-b.json", "rest": "rest-c.json"
    }}), encoding="utf-8")
    (tmp_path / "core-a.json").write_text(json.dumps({"routes": [{"route_id": "r", "name": "R"}], "stops": [], "trips": []}), encoding="utf-8")
    (tmp_path / "patterns-b.json").write_text(json.dumps({"patterns": []}), encoding="utf-8")
    index = _load_crowd_index(tmp_path, None)
    assert "r" in index.routes
    assert index.patterns == {}
