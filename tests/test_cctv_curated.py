import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.config import Settings
from backend.cctv_registry import CctvRegistry, load_registry_file
from backend.store import MemoryStore


def test_depok_featured_registry_is_22_total():
    registry = load_registry_file(Path("data/cctv_registry.json"))
    assert sum(camera.featured for camera in registry.cameras.values()) == 22
    assert sum(camera.featured and camera.provider_id == "atcs_depok" for camera in registry.cameras.values()) == 14
    assert sum(camera.featured and camera.provider_id == "bsw_kotabogor" for camera in registry.cameras.values()) == 8


def test_camera_endpoint_hides_uncurated_until_requested():
    registry = load_registry_file(Path("data/cctv_registry.json"))
    app = create_app(MemoryStore(), Settings(cctv_mock_mode=True), cctv_registry=registry)
    with TestClient(app) as client:
        cameras = client.get("/api/cctv/cameras").json()["cameras"]
        all_cameras = client.get("/api/cctv/cameras?include_uncurated=1").json()["cameras"]
    assert len(cameras) == 22
    assert len(all_cameras) == sum(camera.enabled for camera in registry.cameras.values())
    assert all(camera["featured"] for camera in cameras)


def test_featured_env_override_replaces_depok_selection():
    registry = load_registry_file(Path("data/cctv_registry.json"))
    settings = Settings(cctv_mock_mode=True, depok_featured_camera_ids="cam-depok-10109050")
    app = create_app(MemoryStore(), settings, cctv_registry=registry)
    with TestClient(app) as client:
        cameras = client.get("/api/cctv/cameras").json()["cameras"]
    depok = {camera["camera_id"] for camera in cameras if camera["operator"] == "ATCS Dishub Depok"}
    assert depok == {"cam-depok-10109050"}
