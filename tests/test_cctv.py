import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.api.cctv import MAX_SNAPSHOT_BYTES, PayloadTooLargeError, rewrite_hls_manifest
from backend.api.main import create_app
from backend.cctv_registry import CctvCameraSpec, CctvProvider, CctvRegistry, build_jabodetabek_seed, load_registry_file, parse_registry_payload
from backend.cctv_security import SsrfBlockedError, validate_upstream_url
from backend.config import Settings
from backend.store import MemoryStore, RedisError
from backend.workers.cctv_health import FAILURE_THRESHOLD, check_once


def _sample_registry() -> CctvRegistry:
    providers = {
        "dishub": CctvProvider(
            provider_id="dishub",
            name="Dishub DKI",
            source_type="atcs_dishub",
            cors_policy="restricted",
            referer_required=True,
        ),
        "open": CctvProvider(
            provider_id="open",
            name="Open ATCS",
            source_type="atcs_dishub",
            cors_policy="open",
        ),
    }
    cameras = {
        "cam-direct": CctvCameraSpec(
            camera_id="cam-direct",
            provider_id="open",
            name="Direct Camera",
            corridor="Sudirman",
            zone="Jakarta Pusat",
            lon=106.823,
            lat=-6.195,
            delivery_mode="direct",
            stream_type="hls",
            upstream_stream_url="https://public.cctv.example/direct/index.m3u8",
            upstream_snapshot_url="https://public.cctv.example/direct/snap.jpg",
        ),
        "cam-proxy-snap": CctvCameraSpec(
            camera_id="cam-proxy-snap",
            provider_id="dishub",
            name="Proxy Snapshot",
            corridor="Gatot Subroto",
            zone="Jakarta Selatan",
            lon=106.814,
            lat=-6.220,
            delivery_mode="proxy_snapshot",
            stream_type="snapshot",
            upstream_snapshot_url="https://secret.cctv.example/snap/semanggi.jpg",
            referer_header="https://secret.cctv.example/portal",
            poll_ttl_sec=8,
        ),
        "cam-proxy-hls": CctvCameraSpec(
            camera_id="cam-proxy-hls",
            provider_id="dishub",
            name="Proxy HLS",
            corridor="Cawang",
            zone="Jakarta Timur",
            lon=106.871,
            lat=-6.249,
            delivery_mode="proxy_hls",
            stream_type="hls",
            upstream_stream_url="https://hls.cctv.example/live/cawang/index.m3u8",
            upstream_snapshot_url="https://hls.cctv.example/live/cawang/thumb.jpg",
            referer_header="https://hls.cctv.example/",
        ),
        "cam-ssrf": CctvCameraSpec(
            camera_id="cam-ssrf",
            provider_id="dishub",
            name="Blocked Internal",
            corridor="Internal",
            zone="Jakarta Barat",
            lon=106.790,
            lat=-6.167,
            delivery_mode="proxy_snapshot",
            stream_type="snapshot",
            upstream_snapshot_url="http://169.254.169.254/latest/meta-data/",
        ),
        "cam-disabled": CctvCameraSpec(
            camera_id="cam-disabled",
            provider_id="open",
            name="Disabled",
            corridor="Hidden",
            zone="Depok",
            lon=106.830,
            lat=-6.370,
            delivery_mode="proxy_snapshot",
            stream_type="snapshot",
            upstream_snapshot_url="https://public.cctv.example/disabled.jpg",
            enabled=False,
        ),
    }
    return CctvRegistry(providers=providers, cameras=cameras)


def test_list_cameras_url_resolution_filters_and_etag() -> None:
    store = MemoryStore()
    store.set_cctv_health(
        "cam-proxy-snap",
        {"status": "degraded", "latency_ms": 2100.0, "consecutive_failures": 1, "checked_at": "2026-12-19T01:00:00+07:00"},
    )
    app = create_app(store, Settings(cctv_mock_mode=False), cctv_registry=_sample_registry())

    with TestClient(app) as client:
        resp = client.get("/api/cctv/cameras")
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "public, max-age=30"
        etag = resp.headers["etag"]
        assert client.get("/api/cctv/cameras", headers={"If-None-Match": etag}).status_code == 304

        cams = {c["camera_id"]: c for c in resp.json()["cameras"]}
        assert "cam-disabled" not in cams

        assert cams["cam-direct"]["stream_url"] == "https://public.cctv.example/direct/index.m3u8"
        assert cams["cam-proxy-snap"]["stream_url"] == "/api/cctv/cameras/cam-proxy-snap/snapshot"
        assert cams["cam-proxy-snap"]["snapshot_url"] == "/api/cctv/cameras/cam-proxy-snap/snapshot"
        assert cams["cam-proxy-snap"]["status"] == "degraded"
        assert "secret.cctv.example" not in str(cams["cam-proxy-snap"])
        assert "referer_header" not in cams["cam-proxy-snap"]
        assert cams["cam-proxy-hls"]["stream_url"] == "/api/cctv/cameras/cam-proxy-hls/hls/index.m3u8"
        assert cams["cam-proxy-hls"]["status"] == "degraded"
        assert cams["cam-proxy-hls"]["stream_state"] is None

        # Filter bbox (Jakarta Pusat & Selatan only)
        bbox_resp = client.get("/api/cctv/cameras?bbox=106.80,-6.23,106.84,-6.18")
        assert bbox_resp.status_code == 200
        bbox_ids = {c["camera_id"] for c in bbox_resp.json()["cameras"]}
        assert bbox_ids == {"cam-direct", "cam-proxy-snap"}

        # Filter zone & status
        status_resp = client.get("/api/cctv/cameras?status=degraded")
        assert {c["camera_id"] for c in status_resp.json()["cameras"]} == set(cams)
        zone_resp = client.get("/api/cctv/cameras?zone=Jakarta%20Timur")
        assert [c["camera_id"] for c in zone_resp.json()["cameras"]] == ["cam-proxy-hls"]

        # Direct camera cannot use proxy snapshot endpoint
        assert client.get("/api/cctv/cameras/cam-direct/snapshot").status_code == 403
        # Disabled camera returns 404
        assert client.get("/api/cctv/cameras/cam-disabled/snapshot").status_code == 404


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://127.0.0.1/cam.jpg",
        "http://localhost/cam.jpg",
        "http://10.0.0.5/cam.jpg",
        "http://192.168.1.10/cam.jpg",
        "http://172.16.0.1/cam.jpg",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/cam.jpg",
        "http://[::ffff:127.0.0.1]/cam.jpg",
        "file:///etc/passwd",
        "ftp://public.example/cam.jpg",
        "http://user:pass@public.example/cam.jpg",
    ],
)
def test_ssrf_validator_rejects_private_and_non_http(bad_url: str) -> None:
    with pytest.raises(SsrfBlockedError):
        validate_upstream_url(bad_url, resolve_dns=False)


def test_ssrf_blocked_on_snapshot_endpoint() -> None:
    called = False

    async def fake_fetcher(url: str, headers: dict, max_bytes: int, timeout: float) -> tuple[bytes, str]:
        nonlocal called
        called = True
        return b"should-not-happen", "image/jpeg"

    app = create_app(
        MemoryStore(),
        Settings(cctv_mock_mode=False),
        cctv_registry=_sample_registry(),
        cctv_fetcher=fake_fetcher,
    )
    with TestClient(app) as client:
        resp = client.get("/api/cctv/cameras/cam-ssrf/snapshot")
        assert resp.status_code == 403
        assert called is False


def test_snapshot_cache_and_request_coalescing() -> None:
    call_count = 0
    seen_referers: list[str | None] = []

    async def fake_fetcher(url: str, headers: dict, max_bytes: int, timeout: float) -> tuple[bytes, str]:
        nonlocal call_count
        call_count += 1
        seen_referers.append(headers.get("Referer"))
        await asyncio.sleep(0.05)
        return b"\xff\xd8\xff\xe0FAKEJPEG", "image/jpeg"

    app = create_app(
        MemoryStore(),
        Settings(cctv_mock_mode=False),
        cctv_registry=_sample_registry(),
        cctv_fetcher=fake_fetcher,
    )

    async def run_concurrent() -> tuple[bytes, bytes, bytes]:
        import httpx

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r1, r2 = await asyncio.gather(
                client.get("/api/cctv/cameras/cam-proxy-snap/snapshot"),
                client.get("/api/cctv/cameras/cam-proxy-snap/snapshot"),
            )
            r3 = await client.get("/api/cctv/cameras/cam-proxy-snap/snapshot")
            assert r1.status_code == 200 and r2.status_code == 200 and r3.status_code == 200
            assert r3.headers["x-cache"] == "HIT"
            return r1.content, r2.content, r3.content

    b1, b2, b3 = asyncio.run(run_concurrent())
    assert call_count == 1
    assert seen_referers == ["https://secret.cctv.example/portal"]
    assert b1 == b2 == b3 == b"\xff\xd8\xff\xe0FAKEJPEG"


def test_proxy_limits_concurrent_fetches_and_hides_upstream_errors() -> None:
    import httpx

    async def run() -> None:
        entered = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        async def fetcher(*args):
            nonlocal calls
            calls += 1
            if calls == 8:
                entered.set()
            await release.wait()
            raise PayloadTooLargeError("private upstream details")

        app = create_app(MemoryStore(), cctv_registry=_sample_registry(), cctv_fetcher=fetcher)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            path = "/api/cctv/cameras/cam-proxy-hls/hls/segment?path=seg.ts"
            requests = [asyncio.create_task(client.get(path)) for _ in range(8)]
            try:
                await asyncio.wait_for(entered.wait(), timeout=5)
                busy = await asyncio.wait_for(client.get(path), timeout=5)
                assert busy.status_code == 503
                assert busy.headers["Retry-After"] == "3"
            finally:
                release.set()
                responses = await asyncio.gather(*requests)
            assert all(r.status_code == 502 and "private" not in r.text for r in responses)
            assert (await client.get(path)).status_code == 502

    asyncio.run(run())


def test_snapshot_cache_failure_after_lock_returns_503() -> None:
    class FailingStore(MemoryStore):
        first = True

        def get_cctv_snapshot(self, camera_id):
            if self.first:
                self.first = False
                return None
            raise RedisError("private details")

    app = create_app(FailingStore(), Settings(cctv_mock_mode=True), cctv_registry=_sample_registry())
    with TestClient(app) as client:
        response = client.get("/api/cctv/cameras/cam-proxy-snap/snapshot")
        assert response.status_code == 503
        assert response.json() == {"detail": "State store unavailable"}


def test_snapshot_mock_mode_and_size_cap() -> None:
    mock_app = create_app(
        MemoryStore(),
        Settings(cctv_mock_mode=True),
        cctv_registry=_sample_registry(),
    )
    with TestClient(mock_app) as client:
        resp = client.get("/api/cctv/cameras/cam-proxy-snap/snapshot")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("image/svg+xml")
        assert b"MOCK LIVE" in resp.content
        assert b"Proxy Snapshot" in resp.content

    async def oversized_fetcher(url: str, headers: dict, max_bytes: int, timeout: float) -> tuple[bytes, str]:
        assert max_bytes == MAX_SNAPSHOT_BYTES
        raise PayloadTooLargeError("exceeded 2MB")

    capped_app = create_app(
        MemoryStore(),
        Settings(cctv_mock_mode=False),
        cctv_registry=_sample_registry(),
        cctv_fetcher=oversized_fetcher,
    )
    with TestClient(capped_app) as client:
        assert client.get("/api/cctv/cameras/cam-proxy-snap/snapshot").status_code == 502


def test_hls_manifest_rewrite_and_segment_confinement() -> None:
    manifest = (
        "#EXTM3U\n"
        "#EXT-X-VERSION:3\n"
        '#EXT-X-KEY:METHOD=AES-128,URI="enc.key"\n'
        "#EXTINF:4.0,\n"
        "seg001.ts\n"
        "#EXTINF:4.0,\n"
        "sub/seg002.ts\n"
    )
    rewritten = rewrite_hls_manifest(
        manifest,
        "https://hls.cctv.example/live/cawang/index.m3u8",
        "cam-proxy-hls",
    )
    assert 'URI="/api/cctv/cameras/cam-proxy-hls/hls/segment?path=enc.key"' in rewritten
    assert "/api/cctv/cameras/cam-proxy-hls/hls/segment?path=seg001.ts" in rewritten
    assert "/api/cctv/cameras/cam-proxy-hls/hls/segment?path=sub%2Fseg002.ts" in rewritten

    requested_urls: list[str] = []

    async def fake_fetcher(url: str, headers: dict, max_bytes: int, timeout: float) -> tuple[bytes, str]:
        requested_urls.append(url)
        if url.endswith("index.m3u8"):
            return manifest.encode("utf-8"), "application/vnd.apple.mpegurl"
        return b"TSBYTES", "video/mp2t"

    app = create_app(
        MemoryStore(),
        Settings(cctv_mock_mode=False),
        cctv_registry=_sample_registry(),
        cctv_fetcher=fake_fetcher,
    )
    with TestClient(app) as client:
        m_resp = client.get("/api/cctv/cameras/cam-proxy-hls/hls/index.m3u8")
        assert m_resp.status_code == 200
        assert "/api/cctv/cameras/cam-proxy-hls/hls/segment?path=seg001.ts" in m_resp.text

        s_resp = client.get("/api/cctv/cameras/cam-proxy-hls/hls/segment?path=seg001.ts")
        assert s_resp.status_code == 200 and s_resp.content == b"TSBYTES"

        # Block traversal and arbitrary external URLs
        assert client.get("/api/cctv/cameras/cam-proxy-hls/hls/segment?path=../../etc/passwd").status_code == 400
        assert client.get("/api/cctv/cameras/cam-proxy-hls/hls/segment?path=https://evil.example/a.ts").status_code == 400
        assert client.get("/api/cctv/cameras/cam-proxy-hls/hls/segment?path=/abs/seg.ts").status_code == 400
        assert requested_urls == [
            "https://hls.cctv.example/live/cawang/index.m3u8",
            "https://hls.cctv.example/live/cawang/seg001.ts",
        ]


def test_health_worker_circuit_breaker() -> None:
    store = MemoryStore()
    registry = _sample_registry()
    cam = registry.cameras["cam-proxy-snap"]
    base_time = datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc)
    probe_calls = 0
    should_fail = True

    async def fake_probe(c: CctvCameraSpec) -> float:
        nonlocal probe_calls
        probe_calls += 1
        if should_fail:
            raise TimeoutError("simulated timeout")
        return 42.0

    # Failures 1 & 2 -> degraded
    r1 = asyncio.run(check_once(store, [cam], fake_probe, now=base_time, interval_sec=180))
    assert r1[cam.camera_id]["status"] == "degraded"
    assert r1[cam.camera_id]["consecutive_failures"] == 1

    r2 = asyncio.run(check_once(store, [cam], fake_probe, now=base_time + timedelta(seconds=180), interval_sec=180))
    assert r2[cam.camera_id]["status"] == "degraded"
    assert r2[cam.camera_id]["consecutive_failures"] == 2

    # Failure 3 -> trips circuit breaker to offline (backoff 360s)
    r3 = asyncio.run(check_once(store, [cam], fake_probe, now=base_time + timedelta(seconds=360), interval_sec=180))
    assert r3[cam.camera_id]["status"] == "offline"
    assert r3[cam.camera_id]["consecutive_failures"] == FAILURE_THRESHOLD
    assert probe_calls == 3

    # Check during backoff window (only +180s later < 360s) -> skipped!
    r4 = asyncio.run(check_once(store, [cam], fake_probe, now=base_time + timedelta(seconds=540), interval_sec=180))
    assert r4[cam.camera_id]["status"] == "offline"
    assert probe_calls == 3

    # Check after backoff expires -> recovers to online
    should_fail = False
    r5 = asyncio.run(check_once(store, [cam], fake_probe, now=base_time + timedelta(seconds=800), interval_sec=180))
    assert r5[cam.camera_id]["status"] == "online"
    assert r5[cam.camera_id]["consecutive_failures"] == 0
    assert r5[cam.camera_id]["latency_ms"] == 42.0
    assert probe_calls == 4


def test_jabodetabek_seed_validates() -> None:
    seed = build_jabodetabek_seed()
    assert seed["_illustrative_sample"] is True
    registry = parse_registry_payload(seed)
    assert len(registry.cameras) >= 8
    modes = {c.delivery_mode for c in registry.cameras.values()}
    assert {"direct", "proxy_snapshot", "proxy_hls"}.issubset(modes)


def test_hls_nested_master_playlist_ext_x_map_and_caching() -> None:
    master = (
        "#EXTM3U\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=800000\n"
        "720p/media.m3u8?token=abc\n"
    )
    variant = (
        "#EXTM3U\n"
        '#EXT-X-MAP:URI="init.mp4"\n'
        "#EXTINF:4.0,\n"
        "seg001.m4s?tk=1\n"
    )
    calls: list[str] = []

    async def fake_fetcher(url: str, headers: dict, max_bytes: int, timeout: float) -> tuple[bytes, str]:
        calls.append(url)
        assert "Mozilla/5.0" in headers["User-Agent"]
        if url.endswith("index.m3u8"):
            return master.encode("utf-8"), "application/vnd.apple.mpegurl"
        if "720p/media.m3u8?token=abc" in url:
            return variant.encode("utf-8"), "application/vnd.apple.mpegurl"
        return b"M4SBYTES", "video/iso.segment"

    app = create_app(
        MemoryStore(),
        Settings(cctv_mock_mode=False),
        cctv_registry=_sample_registry(),
        cctv_fetcher=fake_fetcher,
    )
    with TestClient(app) as client:
        r_master = client.get("/api/cctv/cameras/cam-proxy-hls/hls/index.m3u8")
        assert r_master.status_code == 200
        assert "/api/cctv/cameras/cam-proxy-hls/hls/playlist?path=720p%2Fmedia.m3u8%3Ftoken%3Dabc" in r_master.text

        # Second master request hits manifest cache
        r_master2 = client.get("/api/cctv/cameras/cam-proxy-hls/hls/index.m3u8")
        assert r_master2.headers["x-cache"] == "HIT"

        r_var = client.get(
            "/api/cctv/cameras/cam-proxy-hls/hls/playlist",
            params={"path": "720p/media.m3u8?token=abc"},
        )
        assert r_var.status_code == 200
        assert 'URI="/api/cctv/cameras/cam-proxy-hls/hls/segment?path=720p%2Finit.mp4"' in r_var.text
        assert "/api/cctv/cameras/cam-proxy-hls/hls/segment?path=720p%2Fseg001.m4s%3Ftk%3D1" in r_var.text

        r_seg = client.get(
            "/api/cctv/cameras/cam-proxy-hls/hls/segment",
            params={"path": "720p/seg001.m4s?tk=1"},
        )
        assert r_seg.status_code == 200 and r_seg.content == b"M4SBYTES"
        assert calls == [
            "https://hls.cctv.example/live/cawang/index.m3u8",
            "https://hls.cctv.example/live/cawang/720p/media.m3u8?token=abc",
            "https://hls.cctv.example/live/cawang/720p/seg001.m4s?tk=1",
        ]


def test_hls_rejects_cross_host_segment() -> None:
    bad_manifest = "#EXTM3U\n#EXTINF:4.0,\nhttps://evil.other.example/seg.ts\n"

    async def fake_fetcher(url: str, headers: dict, max_bytes: int, timeout: float) -> tuple[bytes, str]:
        return bad_manifest.encode("utf-8"), "application/vnd.apple.mpegurl"

    app = create_app(
        MemoryStore(),
        Settings(cctv_mock_mode=False),
        cctv_registry=_sample_registry(),
        cctv_fetcher=fake_fetcher,
    )
    with TestClient(app) as client:
        assert client.get("/api/cctv/cameras/cam-proxy-hls/hls/index.m3u8").status_code == 502
        assert client.get("/api/cctv/cameras/cam-proxy-hls/hls/segment?path=https://evil.other.example/seg.ts").status_code == 400


def test_probe_cctv_registry_classification_offline() -> None:
    import httpx
    from scripts.probe_cctv_registry import probe_candidate

    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url) == "https://open.example/live.m3u8":
            return httpx.Response(
                200,
                content=b"#EXTM3U\n#EXT-X-VERSION:3\n",
                headers={"Content-Type": "application/vnd.apple.mpegurl", "Access-Control-Allow-Origin": "*"},
            )
        if str(req.url) == "http://atcs.example/cam.m3u8":
            return httpx.Response(
                200,
                content=b"#EXTM3U\n#EXTINF:4.0,\nseg0.ts\n",
                headers={"Content-Type": "application/x-mpegurl"},
            )
        if str(req.url) == "https://closed.example/snap.jpg":
            return httpx.Response(200, content=b"\xff\xd8\xff\xe0JPEG", headers={"Content-Type": "image/jpeg"})
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    c_direct, s_direct = probe_candidate(
        {"camera_id": "c1", "provider_id": "p", "lon": 106.8, "lat": -6.2, "url": "https://open.example/live.m3u8"},
        client=client,
        resolve_dns=False,
    )
    assert c_direct["enabled"] is True
    assert c_direct["stream_type"] == "hls"
    assert c_direct["delivery_mode"] == "direct"
    assert s_direct["status"] == "online"

    c_proxy_hls, _ = probe_candidate(
        {"camera_id": "c2", "provider_id": "p", "lon": 106.8, "lat": -6.2, "url": "http://atcs.example/cam.m3u8"},
        client=client,
        resolve_dns=False,
    )
    assert c_proxy_hls["enabled"] is True
    assert c_proxy_hls["delivery_mode"] == "proxy_hls"

    c_proxy_snap, _ = probe_candidate(
        {"camera_id": "c3", "provider_id": "p", "lon": 106.8, "lat": -6.2, "url": "https://closed.example/snap.jpg"},
        client=client,
        resolve_dns=False,
    )
    assert c_proxy_snap["enabled"] is True
    assert c_proxy_snap["stream_type"] == "snapshot"
    assert c_proxy_snap["delivery_mode"] == "proxy_snapshot"

    c_ssrf, s_ssrf = probe_candidate(
        {"camera_id": "c4", "provider_id": "p", "lon": 106.8, "lat": -6.2, "url": "http://127.0.0.1/internal.m3u8"},
        client=client,
        resolve_dns=False,
    )
    assert c_ssrf["enabled"] is False
    assert s_ssrf["status"].startswith("blocked:")


def test_capture_depok_merge_and_atomic_write(tmp_path) -> None:
    import json
    from scripts.capture_depok_cctv import atomic_write_json, merge_cookies, merge_session_data

    existing_cookies = [
        {"name": "laravel_session", "value": "old", "domain": "dishub.depok.go.id", "path": "/"},
        {"name": "XSRF-TOKEN", "value": "keep", "domain": "dishub.depok.go.id", "path": "/"},
    ]
    incoming_cookies = [
        {"name": "laravel_session", "value": "new", "domain": "dishub.depok.go.id", "path": "/"},
    ]
    merged_c = {c["name"]: c["value"] for c in merge_cookies(existing_cookies, incoming_cookies)}
    assert merged_c == {"laravel_session": "new", "XSRF-TOKEN": "keep"}

    existing_session = {
        "m3u8_urls": ["https://dishub.depok.go.id/vi/1010903.m3u8"],
        "ip": "10.10.90.3",
        "client_token": "tok1",
        "_token": "csrf1",
        "user_agent": "UA1",
        "ip_map": {"1010903": "10.10.90.3"},
    }
    updated_session = merge_session_data(
        existing_session,
        {
            "m3u8_urls": ["https://dishub.depok.go.id/vi/20228060.m3u8"],
            "ip": "20.22.80.60",
            "ip_map": {"20228060": "20.22.80.60"},
        },
    )
    assert updated_session["m3u8_urls"] == [
        "https://dishub.depok.go.id/vi/1010903.m3u8",
        "https://dishub.depok.go.id/vi/20228060.m3u8",
    ]
    assert updated_session["ip_map"] == {"1010903": "10.10.90.3", "20228060": "20.22.80.60"}
    assert updated_session["client_token"] == "tok1"
    assert updated_session["_token"] == "csrf1"

    out_file = tmp_path / "depok_session.json"
    atomic_write_json(out_file, updated_session)
    assert json.loads(out_file.read_text(encoding="utf-8"))["ip_map"]["1010903"] == "10.10.90.3"
    assert not (tmp_path / ".depok_session.json.tmp").exists()


def test_depok_session_auto_reload_and_partial_upload_safety(tmp_path) -> None:
    import json
    import time
    from backend import cctv_depok

    cctv_depok._session_signature = None
    cctv_depok._cached_session = None
    cctv_depok._cached_cookies = None

    sess_path = tmp_path / "depok_session.json"
    cook_path = tmp_path / "depok_cookies.json"
    sess_path.write_text(json.dumps({"_token": "csrf-v1", "client_token": "ct-1"}), encoding="utf-8")
    cook_path.write_text(json.dumps([{"name": "sid", "value": "v1"}]), encoding="utf-8")

    s1, c1 = cctv_depok._load_session_bundle(tmp_path)
    assert s1 is not None and s1["_token"] == "csrf-v1"
    assert c1 is not None and c1[0]["value"] == "v1"

    # Simulate partial scp write (invalid JSON) — must keep previous valid session
    time.sleep(0.02)
    sess_path.write_text('{"_token": "partial', encoding="utf-8")
    s_partial, c_partial = cctv_depok._load_session_bundle(tmp_path)
    assert s_partial is not None and s_partial["_token"] == "csrf-v1"
    assert c_partial is not None and c_partial[0]["value"] == "v1"

    # Complete valid upload — auto-reloads immediately
    time.sleep(0.02)
    sess_path.write_text(json.dumps({"_token": "csrf-v2", "client_token": "ct-2"}), encoding="utf-8")
    cook_path.write_text(json.dumps([{"name": "sid", "value": "v2"}]), encoding="utf-8")
    s2, c2 = cctv_depok._load_session_bundle(tmp_path)
    assert s2 is not None and s2["_token"] == "csrf-v2"
    assert c2 is not None and c2[0]["value"] == "v2"


def test_curated_filter_all_param_and_standby_manifest_response() -> None:
    providers = {
        "atcs_depok": CctvProvider(provider_id="atcs_depok", name="ATCS Depok", source_type="atcs_dishub"),
    }
    cameras = {
        "cam-depok-1010903": CctvCameraSpec(
            camera_id="cam-depok-1010903",
            provider_id="atcs_depok",
            name="Margo City",
            corridor="Margonda",
            zone="Depok",
            lon=106.834,
            lat=-6.369,
            delivery_mode="proxy_hls",
            stream_type="hls",
            upstream_stream_url="https://dishub.depok.go.id/vi/1010903.m3u8",
            featured=True,
        ),
        "cam-depok-10109034": CctvCameraSpec(
            camera_id="cam-depok-10109034",
            provider_id="atcs_depok",
            name="Simpang GDC 1",
            corridor="GDC",
            zone="Depok",
            lon=106.816,
            lat=-6.410,
            delivery_mode="proxy_hls",
            stream_type="hls",
            upstream_stream_url="https://dishub.depok.go.id/vi/10109034.m3u8",
            featured=False,
        ),
    }
    store = MemoryStore()
    store.set_cctv_health("cam-depok-1010903", {"status": "standby", "stream_state": "standby"})

    async def failing_fetcher(url: str, headers: dict, max_bytes: int, timeout: float) -> tuple[bytes, str]:
        from backend.api.cctv import UpstreamFetchError
        raise UpstreamFetchError("Upstream HTTP 404")

    app = create_app(
        store,
        Settings(cctv_mock_mode=False, cctv_curated_only=True),
        cctv_registry=CctvRegistry(providers=providers, cameras=cameras),
        cctv_fetcher=failing_fetcher,
    )
    with TestClient(app) as client:
        default_ids = [c["camera_id"] for c in client.get("/api/cctv/cameras").json()["cameras"]]
        assert default_ids == ["cam-depok-1010903"]

        all_ids = [c["camera_id"] for c in client.get("/api/cctv/cameras?all=true").json()["cameras"]]
        assert set(all_ids) == {"cam-depok-1010903", "cam-depok-10109034"}

        standby_resp = client.get("/api/cctv/cameras/cam-depok-1010903/hls/index.m3u8")
        assert standby_resp.status_code == 503
        assert standby_resp.json()["detail"]["stream_state"] == "standby"


def test_keepalive_sends_heartbeats_to_all_live_featured_despite_single_failure(tmp_path, monkeypatch) -> None:
    import json
    import httpx
    from backend import cctv_depok

    cctv_depok._last_heartbeat_at.clear()
    cctv_depok._session_signature = None
    cctv_depok._cached_session = None
    cctv_depok._cached_cookies = None
    cctv_depok._last_standby_ids = None

    (tmp_path / "depok_session.json").write_text(
        json.dumps({"_token": "csrf1", "client_token": "ct1", "user_agent": "UA"}),
        encoding="utf-8",
    )
    (tmp_path / "depok_cookies.json").write_text(
        json.dumps([{"name": "laravel_session", "value": "ok"}]),
        encoding="utf-8",
    )

    providers = {"atcs_depok": CctvProvider(provider_id="atcs_depok", name="ATCS Depok", source_type="atcs_dishub")}
    cameras = {
        "cam-depok-1010903": CctvCameraSpec(
            camera_id="cam-depok-1010903", provider_id="atcs_depok", name="Cam A", corridor="Depok",
            zone="Depok", lon=106.83, lat=-6.37, delivery_mode="proxy_hls", stream_type="hls",
            upstream_stream_url="https://dishub.depok.go.id/vi/1010903.m3u8", featured=True,
        ),
        "cam-depok-20228060": CctvCameraSpec(
            camera_id="cam-depok-20228060", provider_id="atcs_depok", name="Cam B", corridor="Depok",
            zone="Depok", lon=106.83, lat=-6.37, delivery_mode="proxy_hls", stream_type="hls",
            upstream_stream_url="https://dishub.depok.go.id/vi/20228060.m3u8", featured=True,
        ),
        "cam-depok-10109011": CctvCameraSpec(
            camera_id="cam-depok-10109011", provider_id="atcs_depok", name="Cam Standby", corridor="Depok",
            zone="Depok", lon=106.82, lat=-6.39, delivery_mode="proxy_hls", stream_type="hls",
            upstream_stream_url="https://dishub.depok.go.id/vi/10109011.m3u8", featured=True,
        ),
    }
    hb_ips: list[str] = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.cookies = httpx.Cookies()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            return httpx.Response(
                200,
                json={
                    "cameras": [
                        {"ip": "10.10.90.3", "status_on": 1, "exists": 1},
                        {"ip": "20.22.80.60", "status_on": 1, "exists": 1},
                        {"ip": "10.10.90.11", "status_on": 1, "exists": 0},
                    ]
                },
                request=httpx.Request("GET", url),
            )

        async def post(self, url, data=None, **kwargs):
            ip = (data or {}).get("ip", "")
            hb_ips.append(ip)
            if ip == "10.10.90.3":
                raise httpx.ReadTimeout("simulated timeout on first camera")
            return httpx.Response(200, json={"success": True}, request=httpx.Request("POST", url))

    monkeypatch.setattr(cctv_depok.httpx, "AsyncClient", FakeClient)
    store = MemoryStore()

    async def run_one_cycle():
        task = asyncio.create_task(
            cctv_depok.run_depok_keepalive_loop(
                CctvRegistry(providers=providers, cameras=cameras),
                tmp_path,
                store=store,
                settings=Settings(cctv_curated_only=True),
                interval_sec=0.05,
                status_poll_sec=45.0,
            )
        )
        await asyncio.sleep(0.08)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run_one_cycle())
    assert "10.10.90.3" in hb_ips
    assert "20.22.80.60" in hb_ips
    assert "10.10.90.11" not in hb_ips
    # Failed camera (10.10.90.3) must NOT have _last_heartbeat_at updated; succeeded (20.22.80.60) MUST
    assert "10.10.90.3" not in cctv_depok._last_heartbeat_at
    assert "20.22.80.60" in cctv_depok._last_heartbeat_at
    health = store.cctv_health()
    assert health["cam-depok-1010903"]["stream_state"] == "live"
    assert health["cam-depok-10109011"]["stream_state"] == "standby"


def test_heartbeat_success_false_and_invalid_json_treated_as_failure(tmp_path, caplog) -> None:
    import logging
    import httpx
    from backend import cctv_depok

    cctv_depok._last_heartbeat_at.clear()

    class StubClient:
        def __init__(self, responses):
            self._responses = iter(responses)
            self.cookies = httpx.Cookies()

        async def post(self, url, **kwargs):
            return next(self._responses)

    sem = asyncio.Semaphore(2)
    cookies_path = tmp_path / "depok_cookies.json"

    async def run_checks():
        c1 = StubClient([
            httpx.Response(200, json={"success": False, "message": "stale"}, request=httpx.Request("POST", "https://dishub.depok.go.id/cctv/heartbeat")),
            httpx.Response(200, text="<html>not json</html>", request=httpx.Request("POST", "https://dishub.depok.go.id/cctv/heartbeat")),
            httpx.Response(200, json={"success": True}, request=httpx.Request("POST", "https://dishub.depok.go.id/cctv/heartbeat")),
        ])
        with caplog.at_level(logging.WARNING):
            r_false = await cctv_depok._send_single_heartbeat(c1, sem, "10.10.90.3", "ct", "csrf", "UA", cookies_path, tmp_path)
            r_invalid = await cctv_depok._send_single_heartbeat(c1, sem, "10.10.90.4", "ct", "csrf", "UA", cookies_path, tmp_path)
            r_ok = await cctv_depok._send_single_heartbeat(c1, sem, "10.10.90.5", "ct", "csrf", "UA", cookies_path, tmp_path)
        return r_false, r_invalid, r_ok

    r_false, r_invalid, r_ok = asyncio.run(run_checks())
    assert r_false == ("10.10.90.3", False)
    assert r_invalid == ("10.10.90.4", False)
    assert r_ok == ("10.10.90.5", True)
    assert "10.10.90.3" in caplog.text
    assert "10.10.90.4" in caplog.text


def test_keepalive_grace_window_on_exists_flicker(tmp_path, monkeypatch) -> None:
    import json
    import httpx
    from backend import cctv_depok

    cctv_depok._last_heartbeat_at.clear()
    cctv_depok._session_signature = None
    cctv_depok._cached_session = None
    cctv_depok._cached_cookies = None
    cctv_depok._last_standby_ids = None

    (tmp_path / "depok_session.json").write_text(
        json.dumps({"_token": "csrf1", "client_token": "ct1", "user_agent": "UA"}),
        encoding="utf-8",
    )
    (tmp_path / "depok_cookies.json").write_text(
        json.dumps([{"name": "laravel_session", "value": "ok"}]),
        encoding="utf-8",
    )
    providers = {"atcs_depok": CctvProvider(provider_id="atcs_depok", name="ATCS Depok", source_type="atcs_dishub")}
    cameras = {
        "cam-depok-1010903": CctvCameraSpec(
            camera_id="cam-depok-1010903", provider_id="atcs_depok", name="Cam A", corridor="Depok",
            zone="Depok", lon=106.83, lat=-6.37, delivery_mode="proxy_hls", stream_type="hls",
            upstream_stream_url="https://dishub.depok.go.id/vi/1010903.m3u8", featured=True,
        ),
    }

    # Poll 1: exists=1 (sets grace=2); Poll 2 & 3: exists=0 (still in grace); Poll 4: exists=0 (grace exhausted)
    poll_states = iter([1, 0, 0, 0, 0])
    hb_calls = 0

    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.cookies = httpx.Cookies()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            ex = next(poll_states, 0)
            return httpx.Response(
                200,
                json={"cameras": [{"ip": "10.10.90.3", "status_on": 1, "exists": ex}]},
                request=httpx.Request("GET", url),
            )

        async def post(self, url, data=None, **kwargs):
            nonlocal hb_calls
            hb_calls += 1
            return httpx.Response(200, json={"success": True}, request=httpx.Request("POST", url))

    monkeypatch.setattr(cctv_depok.httpx, "AsyncClient", FakeClient)

    async def run_cycles():
        task = asyncio.create_task(
            cctv_depok.run_depok_keepalive_loop(
                CctvRegistry(providers=providers, cameras=cameras),
                tmp_path,
                settings=Settings(cctv_curated_only=True),
                interval_sec=0.02,
                status_poll_sec=0.01,
                grace_polls=2,
            )
        )
        await asyncio.sleep(0.14)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run_cycles())
    # Initial live poll (1) + 2 grace polls (2, 3) = exactly 3 heartbeats; poll 4+ must stop
    assert hb_calls == 3


def test_serve_live_suppresses_websocket_disconnect_on_close() -> None:
    from fastapi import WebSocketDisconnect
    from backend.api.live import TickHub, serve_live

    class AbruptWs:
        async def accept(self):
            pass

        async def send_json(self, msg):
            pass

        async def receive_json(self):
            raise WebSocketDisconnect(code=1006)

        async def close(self):
            raise WebSocketDisconnect(code=1006)

    store = MemoryStore()
    hub = TickHub(10)
    asyncio.run(serve_live(AbruptWs(), store, hub, "0123456789abcdef"))
    assert len(hub.queues) == 0


def test_warm_core_cap_and_full_enabled_status_sync(tmp_path, monkeypatch) -> None:
    import json
    import httpx
    from backend import cctv_depok

    cctv_depok.reset_depok_runtime_state()
    (tmp_path / "depok_session.json").write_text(
        json.dumps({"_token": "csrf1", "client_token": "ct1", "user_agent": "UA"}),
        encoding="utf-8",
    )
    (tmp_path / "depok_cookies.json").write_text(
        json.dumps([{"name": "laravel_session", "value": "ok"}]),
        encoding="utf-8",
    )

    providers = {"atcs_depok": CctvProvider(provider_id="atcs_depok", name="ATCS Depok", source_type="atcs_dishub")}
    cameras = {
        "cam-depok-101": CctvCameraSpec(
            camera_id="cam-depok-101", provider_id="atcs_depok", name="Feat 1", corridor="Depok",
            zone="Depok", lon=106.83, lat=-6.37, delivery_mode="proxy_hls", stream_type="hls",
            upstream_stream_url="https://dishub.depok.go.id/vi/101.m3u8", featured=True, enabled=True,
        ),
        "cam-depok-102": CctvCameraSpec(
            camera_id="cam-depok-102", provider_id="atcs_depok", name="Feat 2", corridor="Depok",
            zone="Depok", lon=106.83, lat=-6.37, delivery_mode="proxy_hls", stream_type="hls",
            upstream_stream_url="https://dishub.depok.go.id/vi/102.m3u8", featured=True, enabled=True,
        ),
        "cam-depok-103": CctvCameraSpec(
            camera_id="cam-depok-103", provider_id="atcs_depok", name="Feat 3", corridor="Depok",
            zone="Depok", lon=106.83, lat=-6.37, delivery_mode="proxy_hls", stream_type="hls",
            upstream_stream_url="https://dishub.depok.go.id/vi/103.m3u8", featured=True, enabled=True,
        ),
        "cam-depok-201": CctvCameraSpec(
            camera_id="cam-depok-201", provider_id="atcs_depok", name="Extra Standby", corridor="Depok",
            zone="Depok", lon=106.83, lat=-6.37, delivery_mode="proxy_hls", stream_type="hls",
            upstream_stream_url="https://dishub.depok.go.id/vi/201.m3u8", featured=False, enabled=True,
        ),
        "cam-depok-202": CctvCameraSpec(
            camera_id="cam-depok-202", provider_id="atcs_depok", name="Extra Offline", corridor="Depok",
            zone="Depok", lon=106.83, lat=-6.37, delivery_mode="proxy_hls", stream_type="hls",
            upstream_stream_url="https://dishub.depok.go.id/vi/202.m3u8", featured=False, enabled=True,
        ),
    }

    started_ips: list[str] = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.cookies = httpx.Cookies()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            return httpx.Response(
                200,
                json={
                    "cameras": [
                        {"ip": "1.0.1", "nama_cctv": "Feat 1", "status_on": 1, "exists": 0},
                        {"ip": "1.0.2", "nama_cctv": "Feat 2", "status_on": 1, "exists": 0},
                        {"ip": "1.0.3", "nama_cctv": "Feat 3", "status_on": 1, "exists": 0},
                        {"ip": "2.0.1", "nama_cctv": "Extra Standby", "status_on": 1, "exists": 0},
                        {"ip": "2.0.2", "nama_cctv": "Extra Offline", "status_on": 0, "exists": 0},
                    ]
                },
                request=httpx.Request("GET", url),
            )

        async def post(self, url, data=None, **kwargs):
            ip = (data or {}).get("ip", "")
            if "/start-stream" in url:
                started_ips.append(ip)
                return httpx.Response(
                    200,
                    json={"success": True, "status": "starting", "url": f"https://dishub.depok.go.id/vi/{ip.replace('.', '')}.m3u8"},
                    request=httpx.Request("POST", url),
                )
            return httpx.Response(200, json={"success": True}, request=httpx.Request("POST", url))

    monkeypatch.setattr(cctv_depok.httpx, "AsyncClient", FakeClient)
    store = MemoryStore()

    async def run():
        task = asyncio.create_task(
            cctv_depok.run_depok_keepalive_loop(
                CctvRegistry(providers=providers, cameras=cameras),
                tmp_path,
                store=store,
                settings=Settings(cctv_curated_only=True),
                interval_sec=0.05,
                status_poll_sec=0.05,
                auto_start=True,
                max_warm_cameras=2,
                max_start_per_cycle=4,
            )
        )
        await asyncio.sleep(0.08)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert len(started_ips) == 2
    assert set(started_ips) == {"1.0.1", "1.0.2"}

    # All 5 enabled cameras must have honest health status synced into store.
    health = store.cctv_health()
    assert health["cam-depok-103"]["stream_state"] == "standby"
    assert health["cam-depok-201"]["stream_state"] == "standby"
    assert health["cam-depok-202"]["stream_state"] == "offline"

    # ?all=true must report non-featured standby camera as standby, never online.
    app = create_app(store, Settings(cctv_mock_mode=False, cctv_curated_only=True), cctv_registry=CctvRegistry(providers=providers, cameras=cameras))
    with TestClient(app) as client:
        all_cams = {c["camera_id"]: c for c in client.get("/api/cctv/cameras?all=true").json()["cameras"]}
        assert all_cams["cam-depok-201"]["status"] == "standby"
        assert all_cams["cam-depok-201"]["stream_state"] == "standby"
        assert all_cams["cam-depok-202"]["status"] == "offline"


def test_auto_wake_on_click_coalescing_and_offline_guard(tmp_path, monkeypatch) -> None:
    import json
    import httpx
    from backend import cctv_depok

    cctv_depok.reset_depok_runtime_state()
    monkeypatch.setenv("DEPOK_SESSION_DIR", str(tmp_path))
    monkeypatch.setenv("DEPOK_AUTO_START", "1")
    monkeypatch.setenv("DEPOK_WAKE_COOLDOWN_SEC", "15")

    (tmp_path / "depok_session.json").write_text(
        json.dumps({"_token": "csrf1", "client_token": "ct1", "user_agent": "UA", "ip_map": {"201": "2.0.1", "202": "2.0.2"}}),
        encoding="utf-8",
    )
    (tmp_path / "depok_cookies.json").write_text(
        json.dumps([{"name": "laravel_session", "value": "ok"}]),
        encoding="utf-8",
    )

    providers = {"atcs_depok": CctvProvider(provider_id="atcs_depok", name="ATCS Depok", source_type="atcs_dishub")}
    cameras = {
        "cam-depok-201": CctvCameraSpec(
            camera_id="cam-depok-201", provider_id="atcs_depok", name="Extra Standby", corridor="Depok",
            zone="Depok", lon=106.83, lat=-6.37, delivery_mode="proxy_hls", stream_type="hls",
            upstream_stream_url="https://dishub.depok.go.id/vi/201.m3u8", featured=False, enabled=True,
        ),
        "cam-depok-202": CctvCameraSpec(
            camera_id="cam-depok-202", provider_id="atcs_depok", name="Extra Offline", corridor="Depok",
            zone="Depok", lon=106.83, lat=-6.37, delivery_mode="proxy_hls", stream_type="hls",
            upstream_stream_url="https://dishub.depok.go.id/vi/202.m3u8", featured=False, enabled=True,
        ),
    }

    start_calls: list[str] = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.cookies = httpx.Cookies()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, data=None, **kwargs):
            ip = (data or {}).get("ip", "")
            start_calls.append(ip)
            await asyncio.sleep(0.05)
            return httpx.Response(
                200,
                json={"success": True, "status": "starting", "url": f"https://dishub.depok.go.id/vi/{ip.replace('.', '')}.m3u8"},
                request=httpx.Request("POST", url),
            )

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(cctv_depok.httpx, "AsyncClient", FakeClient)

    store = MemoryStore()
    store.set_cctv_health("cam-depok-201", {"status": "standby", "stream_state": "standby"})
    store.set_cctv_health("cam-depok-202", {"status": "offline", "stream_state": "offline"})

    async def fake_fetcher(url: str, headers: dict, max_bytes: int, timeout: float) -> tuple[bytes, str]:
        from backend.api.cctv import UpstreamFetchError
        raise UpstreamFetchError("Upstream HTTP 404")

    app = create_app(
        store,
        Settings(cctv_mock_mode=False),
        cctv_registry=CctvRegistry(providers=providers, cameras=cameras),
        cctv_fetcher=fake_fetcher,
    )

    async def run_parallel():
        transport = httpx.ASGITransport(app=app)
        async with real_async_client(transport=transport, base_url="http://test") as client:
            responses = await asyncio.gather(
                *(client.get("/api/cctv/cameras/cam-depok-201/hls/index.m3u8") for _ in range(4))
            )
            offline_resp = await client.get("/api/cctv/cameras/cam-depok-202/hls/index.m3u8")
            return responses, offline_resp

    responses, offline_resp = asyncio.run(run_parallel())
    assert len(start_calls) == 1
    assert start_calls == ["2.0.1"]
    for resp in responses:
        assert resp.status_code == 503
        assert resp.json()["detail"]["stream_state"] == "starting"
        assert resp.json()["detail"]["retry_after_sec"] == 3
    assert offline_resp.status_code == 503
    assert offline_resp.json()["detail"]["stream_state"] == "offline"


def test_viewer_lease_heartbeat_and_stop_stream_on_expiry(tmp_path, monkeypatch) -> None:
    import json
    import httpx
    from backend import cctv_depok

    cctv_depok.reset_depok_runtime_state()
    (tmp_path / "depok_session.json").write_text(
        json.dumps({"_token": "csrf1", "client_token": "ct1", "user_agent": "UA", "ip_map": {"101": "1.0.1", "201": "2.0.1"}}),
        encoding="utf-8",
    )
    (tmp_path / "depok_cookies.json").write_text(
        json.dumps([{"name": "laravel_session", "value": "ok"}]),
        encoding="utf-8",
    )

    providers = {"atcs_depok": CctvProvider(provider_id="atcs_depok", name="ATCS Depok", source_type="atcs_dishub")}
    warm_cam = CctvCameraSpec(
        camera_id="cam-depok-101", provider_id="atcs_depok", name="Warm 1", corridor="Depok",
        zone="Depok", lon=106.83, lat=-6.37, delivery_mode="proxy_hls", stream_type="hls",
        upstream_stream_url="https://dishub.depok.go.id/vi/101.m3u8", featured=True, enabled=True,
    )
    leased_cam = CctvCameraSpec(
        camera_id="cam-depok-201", provider_id="atcs_depok", name="Leased 1", corridor="Depok",
        zone="Depok", lon=106.83, lat=-6.37, delivery_mode="proxy_hls", stream_type="hls",
        upstream_stream_url="https://dishub.depok.go.id/vi/201.m3u8", featured=False, enabled=True,
    )
    cameras = {"cam-depok-101": warm_cam, "cam-depok-201": leased_cam}

    hb_ips: list[str] = []
    stop_ips: list[str] = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.cookies = httpx.Cookies()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            return httpx.Response(
                200,
                json={
                    "cameras": [
                        {"ip": "1.0.1", "nama_cctv": "Warm 1", "status_on": 1, "exists": 1},
                        {"ip": "2.0.1", "nama_cctv": "Leased 1", "status_on": 1, "exists": 0 if "2.0.1" in stop_ips else 1},
                    ]
                },
                request=httpx.Request("GET", url),
            )

        async def post(self, url, data=None, **kwargs):
            ip = (data or {}).get("ip", "")
            if "/heartbeat" in url:
                hb_ips.append(ip)
            elif "/stop-stream" in url:
                stop_ips.append(ip)
            return httpx.Response(200, json={"success": True}, request=httpx.Request("POST", url))

    monkeypatch.setattr(cctv_depok.httpx, "AsyncClient", FakeClient)
    store = MemoryStore()

    async def run():
        cctv_depok.touch_depok_viewer_lease(leased_cam, lease_sec=0.14)
        task = asyncio.create_task(
            cctv_depok.run_depok_keepalive_loop(
                CctvRegistry(providers=providers, cameras=cameras),
                tmp_path,
                store=store,
                settings=Settings(cctv_curated_only=True),
                interval_sec=0.05,
                status_poll_sec=0.05,
                auto_start=False,
                max_warm_cameras=1,
            )
        )
        # While lease is active, both warm and leased receive heartbeats.
        await asyncio.sleep(0.08)
        assert "1.0.1" in hb_ips
        assert "2.0.1" in hb_ips
        assert stop_ips == []

        # Wait past lease expiry; non-warm camera must be stopped and removed from heartbeats.
        await asyncio.sleep(0.18)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert "2.0.1" in stop_ips
    assert "1.0.1" not in stop_ips
    assert store.cctv_health()["cam-depok-201"]["stream_state"] == "standby"


def test_auto_bootstrap_and_rebootstrap_on_419(tmp_path, monkeypatch) -> None:
    import json
    import httpx
    from backend import cctv_depok

    cctv_depok.reset_depok_runtime_state()
    bootstrap_calls = 0
    statuses_calls = 0

    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.cookies = httpx.Cookies()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            nonlocal bootstrap_calls, statuses_calls
            if url.endswith("/cctv"):
                bootstrap_calls += 1
                token = f"csrf-token-{bootstrap_calls}"
                self.cookies.set("XSRF-TOKEN", f"xsrf-{bootstrap_calls}", domain="dishub.depok.go.id", path="/")
                self.cookies.set("dishub_kota_depok_session", f"sess-{bootstrap_calls}", domain="dishub.depok.go.id", path="/")
                html = f'<html><head><meta name="csrf-token" content="{token}"></head></html>'
                return httpx.Response(200, text=html, request=httpx.Request("GET", url))

            statuses_calls += 1
            if statuses_calls == 1:
                return httpx.Response(419, text="CSRF token mismatch", request=httpx.Request("GET", url))
            return httpx.Response(
                200,
                json={"cameras": [{"ip": "1.0.1", "nama_cctv": "Cam 1", "status_on": 1, "exists": 1}]},
                request=httpx.Request("GET", url),
            )

        async def post(self, url, data=None, **kwargs):
            return httpx.Response(200, json={"success": True}, request=httpx.Request("POST", url))

    monkeypatch.setattr(cctv_depok.httpx, "AsyncClient", FakeClient)
    providers = {"atcs_depok": CctvProvider(provider_id="atcs_depok", name="ATCS Depok", source_type="atcs_dishub")}
    cameras = {
        "cam-depok-101": CctvCameraSpec(
            camera_id="cam-depok-101", provider_id="atcs_depok", name="Cam 1", corridor="Depok",
            zone="Depok", lon=106.83, lat=-6.37, delivery_mode="proxy_hls", stream_type="hls",
            upstream_stream_url="https://dishub.depok.go.id/vi/101.m3u8", featured=True, enabled=True,
        ),
    }
    store = MemoryStore()

    async def run():
        task = asyncio.create_task(
            cctv_depok.run_depok_keepalive_loop(
                CctvRegistry(providers=providers, cameras=cameras),
                tmp_path,
                store=store,
                settings=Settings(cctv_curated_only=True),
                interval_sec=0.04,
                status_poll_sec=0.04,
                auto_bootstrap=True,
                auto_start=False,
            )
        )
        # Wait long enough for initial bootstrap -> 419 -> re-bootstrap -> successful statuses poll.
        # Keep note: re-bootstrap inside loop has 60s guard, so check initial bootstrap first then reset last_bootstrap_attempt via test?
        await asyncio.sleep(0.08)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert bootstrap_calls == 1
    assert statuses_calls >= 1
    saved_session = json.loads((tmp_path / "depok_session.json").read_text(encoding="utf-8"))
    assert saved_session["_token"] == "csrf-token-1"

    # Now test direct wake re-bootstrap on HTTP 419:
    monkeypatch.setenv("DEPOK_AUTO_BOOTSTRAP", "1")
    monkeypatch.setenv("DEPOK_WAKE_COOLDOWN_SEC", "1")
    cctv_depok._on_demand_started_at.clear()
    post_tokens: list[str] = []

    class FakeWakeClient:
        def __init__(self, *args, **kwargs):
            self.cookies = httpx.Cookies()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            nonlocal bootstrap_calls
            bootstrap_calls += 1
            token = f"csrf-token-{bootstrap_calls}"
            self.cookies.set("XSRF-TOKEN", f"xsrf-{bootstrap_calls}", domain="dishub.depok.go.id", path="/")
            return httpx.Response(
                200,
                text=f'<html><head><meta name="csrf-token" content="{token}"></head></html>',
                request=httpx.Request("GET", url),
            )

        async def post(self, url, data=None, **kwargs):
            tok = (data or {}).get("_token", "")
            post_tokens.append(tok)
            if tok == "csrf-token-1":
                return httpx.Response(419, text="CSRF mismatch", request=httpx.Request("POST", url))
            return httpx.Response(
                200,
                json={"success": True, "status": "starting", "url": "https://dishub.depok.go.id/vi/101.m3u8"},
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(cctv_depok.httpx, "AsyncClient", FakeWakeClient)
    saved_session["ip_map"] = {"101": "1.0.1"}
    (tmp_path / "depok_session.json").write_text(json.dumps(saved_session), encoding="utf-8")
    result = asyncio.run(cctv_depok.request_depok_camera_wake(cameras["cam-depok-101"], session_dir=tmp_path, store=store))
    assert result == "starting"
    assert post_tokens == ["csrf-token-1", "csrf-token-2"]
    refreshed_session = json.loads((tmp_path / "depok_session.json").read_text(encoding="utf-8"))
    assert refreshed_session["_token"] == "csrf-token-2"
